use std::{io::{Read, Write}, net::{Ipv4Addr, SocketAddr, TcpStream}, time::Duration};

use reqwest::{header::HeaderValue, Url};
use serde_json::{json, Value};
use tauri::{AppHandle, State};

use super::ChatEngine;
use crate::memory::MemorySidecar;

const VERSION: &str = "2025-06-18";

struct Mcp<'a> {
    client: &'a reqwest::Client,
    url: Url,
    session: Option<HeaderValue>,
    version: String,
}

impl Mcp<'_> {
    fn request(&self, method: reqwest::Method) -> reqwest::RequestBuilder {
        let mut request = self.client.request(method, self.url.clone()).timeout(Duration::from_secs(8))
            .header("Accept", "application/json, text/event-stream")
            .header("MCP-Protocol-Version", &self.version);
        if let Some(session) = &self.session { request = request.header("Mcp-Session-Id", session); }
        request
    }

    async fn call(&mut self, id: Option<u32>, method: &str, params: Option<Value>) -> Result<Value, String> {
        let mut message = json!({"jsonrpc":"2.0", "method":method});
        if let Some(id) = id { message["id"] = json!(id); }
        if let Some(params) = params { message["params"] = params; }
        let mut request = self.request(reqwest::Method::POST);
        if method == "tools/call" && message.pointer("/params/arguments/code").is_some() {
            request = request.timeout(Duration::from_secs(60));
        }
        let mut response = request.json(&message).send().await.map_err(|e| e.to_string())?;
        if !response.status().is_success() { return Err(format!("Blender MCP HTTP {}", response.status())); }
        if method == "initialize" { self.session = response.headers().get("Mcp-Session-Id").cloned(); }
        let Some(id) = id else { return Ok(Value::Null) };
        let stream = response.headers().get("content-type").is_some_and(|kind| kind.as_bytes().starts_with(b"text/event-stream"));
        let mut body = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|e| e.to_string())? {
            if body.len() + chunk.len() > 1_000_000 { return Err("blender_response_too_large".into()); }
            body.extend(chunk);
            if stream {
                while let Some(end) = body.iter().position(|byte| *byte == b'\n') {
                    let line: Vec<_> = body.drain(..=end).collect();
                    let Some(data) = line.strip_prefix(b"data:") else { continue };
                    if let Ok(value) = serde_json::from_slice::<Value>(data) {
                        if value.get("id").and_then(Value::as_u64) == Some(id.into()) { return rpc_result(value); }
                    }
                }
            }
        }
        if stream { return Err("No MCP response received.".into()); }
        rpc_result(serde_json::from_slice(&body).map_err(|e| e.to_string())?)
    }
}

fn rpc_result(value: Value) -> Result<Value, String> {
    if let Some(error) = value.pointer("/error/message").and_then(Value::as_str) { return Err(error.into()); }
    value.get("result").cloned().ok_or_else(|| "Invalid Blender MCP response.".into())
}

#[derive(Clone, Copy)]
enum Action<'a> {
    Scene,
    Execute(&'a str),
}

impl Action<'_> {
    fn names(self) -> &'static [&'static str] {
        match self {
            Self::Scene => &["get_scene_info", "blender_get_scene_info", "scene_info"],
            Self::Execute(_) => &["execute_blender_code", "blender_execute_code", "execute_code"],
        }
    }

    fn arguments(self) -> Value {
        match self {
            Self::Scene => json!({}),
            Self::Execute(code) => json!({"code": code}),
        }
    }
}

async fn mcp_action(endpoint: &str, client: &reqwest::Client, action: Action<'_>) -> Result<Value, String> {
    let url = Url::parse(endpoint).map_err(|_| "invalid_mcp_endpoint")?;
    if url.scheme() != "http" || !matches!(url.host_str(), Some("127.0.0.1" | "[::1]"))
        || !url.username().is_empty() || url.password().is_some() {
        return Err("invalid_mcp_endpoint".into());
    }
    let mut mcp = Mcp { client, url, session: None, version: VERSION.into() };
    let initialization = mcp.call(Some(1), "initialize", Some(json!({"protocolVersion": VERSION,
        "capabilities":{}, "clientInfo":{"name":"Prism", "version":"0.3.0"}}))).await?;
    mcp.version = initialization.get("protocolVersion").and_then(Value::as_str).ok_or("Missing MCP version.")?.to_owned();
    let result = async {
        mcp.call(None, "notifications/initialized", None).await?;
        let tools = mcp.call(Some(2), "tools/list", None).await?;
        let tools = tools.get("tools").and_then(Value::as_array).ok_or("No Blender MCP tools available.")?;
        let name = tools.iter().filter_map(|tool| tool.get("name").and_then(Value::as_str))
            .find(|name| action.names().contains(name))
            .ok_or(match action { Action::Scene => "blender_scene_tool_missing", Action::Execute(_) => "blender_code_tool_missing" })?;
        let response = mcp.call(Some(3), "tools/call", Some(json!({"name": name, "arguments": action.arguments()}))).await?;
        if response.get("isError").and_then(Value::as_bool) == Some(true) {
            return Err(response.pointer("/content/0/text").and_then(Value::as_str).unwrap_or("Blender MCP tool failed.").into());
        }
        Ok(response.get("structuredContent").cloned().unwrap_or(response))
    }.await;
    if mcp.session.is_some() { let _ = mcp.request(reqwest::Method::DELETE).timeout(Duration::from_secs(2)).send().await; }
    result
}

// The standard BlenderMCP add-on exposes this local socket to its external MCP server.
fn addon_action(port: u16, action: Action<'_>) -> Result<Value, String> {
    let address = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_secs(3)).map_err(|_| "blender_not_connected")?;
    let timeout = match action { Action::Scene => 5, Action::Execute(_) => 60 };
    stream.set_read_timeout(Some(Duration::from_secs(timeout))).map_err(|e| e.to_string())?;
    stream.set_write_timeout(Some(Duration::from_secs(3))).map_err(|e| e.to_string())?;
    let command = match action { Action::Scene => "get_scene_info", Action::Execute(_) => "execute_code" };
    let payload = json!({"type": command, "params": action.arguments()});
    stream.write_all(payload.to_string().as_bytes()).map_err(|e| e.to_string())?;
    let mut response = Vec::new();
    let mut chunk = [0; 8192];
    loop {
        let bytes = stream.read(&mut chunk).map_err(|e| e.to_string())?;
        if bytes == 0 { return Err("Invalid Blender add-on response.".into()); }
        if response.len() + bytes > 1_000_000 { return Err("blender_response_too_large".into()); }
        response.extend_from_slice(&chunk[..bytes]);
        if let Ok(message) = serde_json::from_slice::<Value>(&response) {
            if message.get("status").and_then(Value::as_str) == Some("success") {
                return message.get("result").cloned().ok_or_else(|| "Blender scene is empty.".into());
            }
            return Err(message.get("message").and_then(Value::as_str).unwrap_or("Blender add-on failed.").into());
        }
    }
}

#[tauri::command]
pub async fn blender_scene(
    app: AppHandle,
    engine: State<'_, ChatEngine>,
    sidecar: State<'_, MemorySidecar>,
    endpoint: Option<String>,
) -> Result<String, String> {
    let data = if let Some(endpoint) = endpoint.as_deref().map(str::trim).filter(|text| !text.is_empty()) {
        mcp_action(endpoint, &engine.client, Action::Scene).await?
    } else {
        match tauri::async_runtime::spawn_blocking(|| addon_action(9876, Action::Scene)).await.map_err(|e| e.to_string())? {
            Ok(live) => live,
            Err(_) => {
                // Zero-setup fallback on ANY PC: query Prism's always-active headless Blender bridge.
                sidecar.request_json(&app, "GET", "/v1/blender/scene_info", None).await?
            }
        }
    };
    let mut payload = serde_json::to_string_pretty(&data).map_err(|e| e.to_string())?;
    if payload.chars().count() > 4000 {
        payload = payload.chars().take(4000).collect();
        payload.push_str("\n[truncated]");
    }
    Ok(payload)
}

#[tauri::command]
pub async fn blender_execute(
    app: AppHandle,
    engine: State<'_, ChatEngine>,
    sidecar: State<'_, MemorySidecar>,
    endpoint: Option<String>,
    code: String,
    session_id: Option<String>,
    workspace: Option<String>,
) -> Result<String, String> {
    if code.trim().is_empty() || code.len() > 40_000 { return Err("blender_invalid_code".into()); }
    let result = if let Some(endpoint) = endpoint.as_deref().map(str::trim).filter(|text| !text.is_empty()) {
        mcp_action(endpoint, &engine.client, Action::Execute(&code)).await?
    } else {
        let code_clone = code.clone();
        match tauri::async_runtime::spawn_blocking(move || addon_action(9876, Action::Execute(&code_clone)))
            .await.map_err(|e| e.to_string())?
        {
            Ok(live) => live,
            Err(_) => {
                // Always-active fallback on ANY PC (Windows/macOS/Linux): execute via Headless Blender + Scene.blend!
                let body = json!({
                    "session_id": session_id.unwrap_or_else(|| "default".into()),
                    "workspace": workspace,
                    "code": code,
                    "render_preview": true,
                });
                let headless = sidecar.request_json(&app, "POST", "/v1/blender/execute", Some(body)).await?;
                if headless.get("ok").and_then(Value::as_bool) != Some(true) {
                    return Err(headless.get("error").and_then(Value::as_str).unwrap_or("Blender script failed.").into());
                }
                let count = headless.pointer("/summary/object_count").and_then(Value::as_u64).unwrap_or(0);
                let scene = headless.get("scene_path").and_then(Value::as_str).unwrap_or("Scene.blend");
                return Ok(format!("Scena aggiornata ({count} oggetti) · {scene}"));
            }
        }
    };
    if result.get("executed").and_then(Value::as_bool) == Some(false) {
        return Err(result.get("error").and_then(Value::as_str).unwrap_or("Blender script failed.").into());
    }
    let output = result.as_str().or_else(|| result.get("result").and_then(Value::as_str))
        .or_else(|| result.pointer("/content/0/text").and_then(Value::as_str)).unwrap_or_default();
    Ok(output.trim().chars().take(1000).collect())
}
