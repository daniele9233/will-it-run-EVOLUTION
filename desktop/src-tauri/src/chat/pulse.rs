//! The signs of life of a model that answers in the chat without tools: a silent model is either slow or stuck,
//! and the difference must not be left to the person who waits. The agent does the same in `prism_core/watchdog.py`.

use std::time::Duration;
use tokio::time::Instant;

/// How long a silence may last.
pub struct Patience {
    /// Before the first word: a long request on a slow computer takes time.
    pub reading: Duration,
    pub writing: Duration,
    /// When, and how often, the engine is asked whether it is working.
    pub ask_after: Duration,
    pub ask_every: Duration,
}

pub const PATIENCE: Patience = Patience {
    reading: Duration::from_secs(300), writing: Duration::from_secs(60),
    ask_after: Duration::from_secs(4), ask_every: Duration::from_secs(4), // a slow model proves it is alive before anybody worries
};

pub enum Heard<'a> { Line(&'a [u8]), Nothing(Duration) }

#[derive(PartialEq)]
pub enum Then { Reading, Writing, Done }

/// How long the computer was asleep, and the model with it, when a tick comes much later than it should.
fn asleep(since_last_tick: Duration) -> Duration {
    if since_last_tick > Duration::from_secs(5) { since_last_tick } else { Duration::ZERO }
}

/// What llama-server says it has done so far: it counts even when nothing is ready to be sent.
async fn work_done(request: reqwest::RequestBuilder) -> Option<String> {
    let slots: serde_json::Value = request.timeout(Duration::from_secs(20)).send().await.ok()?.error_for_status().ok()?.json().await.ok()?;
    let busy: Vec<_> = slots.as_array()?.iter()
        .filter(|slot| slot["is_processing"] == true)
        .map(|slot| (&slot["id"], &slot["n_prompt_tokens_processed"], slot["next_token"].as_array().map(|steps| {
            steps.iter().map(|step| step["n_decoded"].to_string()).collect::<Vec<_>>()
        })))
        .collect();
    (!busy.is_empty()).then(|| format!("{busy:?}"))
}

/// Read an answer line by line until `each` says it is done. While the model is silent `each` hears for how long.
/// Only silence has a limit, not the whole answer.
pub async fn follow(
    request: reqwest::RequestBuilder, slots: Option<reqwest::RequestBuilder>, patience: &Patience,
    mut each: impl FnMut(Heard<'_>) -> Result<Then, String>,
) -> Result<(), String> {
    let closed = |error: reqwest::Error| if error.is_builder() { error.to_string() } else { "stream_closed".to_owned() };
    let answer = request.timeout(Duration::from_secs(86_400)).send();
    tokio::pin!(answer);
    let mut response: Option<reqwest::Response> = None;
    let mut tick = tokio::time::interval(Duration::from_millis(150));
    let (mut heard, mut asked, mut ticked) = (Instant::now(), Instant::now(), Instant::now());
    let (mut writing, mut work) = (false, None::<String>);
    let mut asking: Option<std::pin::Pin<Box<dyn std::future::Future<Output = Option<String>> + Send>>> = None;
    let mut pending = Vec::new();
    loop {
        tokio::select! {
            biased;
            started = &mut answer, if response.is_none() => {
                let started = started.map_err(closed)?;
                let status = started.status();
                if !status.is_success() {
                    let refusal = started.json::<serde_json::Value>().await.unwrap_or_default();
                    return Err(refusal.pointer("/error/message").and_then(|value| value.as_str())
                        .map_or_else(|| format!("llama-server: HTTP {status}"), str::to_owned));
                }
                heard = Instant::now();
                response = Some(started);
            }
            bytes = async { response.as_mut().unwrap().chunk().await }, if response.is_some() => {
                let Some(bytes) = bytes.map_err(closed)? else { return Err("stream_closed".into()) };
                heard = Instant::now();
                pending.extend_from_slice(&bytes);
                let mut consumed = 0;
                for line in pending.split_inclusive(|byte| *byte == b'\n') {
                    if line.last() != Some(&b'\n') { break; }
                    consumed += line.len();
                    match each(Heard::Line(line))? {
                        Then::Done => return Ok(()),
                        Then::Writing => writing = true,
                        Then::Reading => {}
                    }
                }
                pending.drain(..consumed);
            }
            now = async { asking.as_mut().unwrap().await }, if asking.is_some() => {
                asking = None;
                if now.is_some() && work.is_some() && now != work { heard = Instant::now(); }
                work = now;
            }
            _ = tick.tick() => {
                heard = (heard + asleep(ticked.elapsed())).min(Instant::now());
                ticked = Instant::now();
                let quiet = heard.elapsed();
                each(Heard::Nothing(quiet))?;
                if quiet > if writing { patience.writing } else { patience.reading } { return Err("model_stuck".into()); }
                if quiet > patience.ask_after && asked.elapsed() > patience.ask_every && asking.is_none() {
                    asked = Instant::now();
                    asking = slots.as_ref().and_then(reqwest::RequestBuilder::try_clone).map(|request| Box::pin(work_done(request)) as _);
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::{TcpListener, TcpStream};
    use std::sync::atomic::{AtomicU64, Ordering};

    const HEAD: &str = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n";
    static WORK: AtomicU64 = AtomicU64::new(0);

    /// An engine that answers `/slots` with `work`, and everything else with `talk`.
    fn engine(work: fn() -> u64, talk: fn(&mut TcpStream)) -> String {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        std::thread::spawn(move || {
            for stream in listener.incoming() {
                let mut stream = stream.unwrap();
                std::thread::spawn(move || {
                    let mut asked = [0; 4096];
                    let read = stream.read(&mut asked).unwrap();
                    if asked[..read].starts_with(b"GET /slots") {
                        let body = format!(r#"[{{"id":0,"is_processing":true,"next_token":[{{"n_decoded":{}}}]}}]"#, work());
                        let _ = write!(stream, "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len());
                    } else {
                        talk(&mut stream);
                    }
                });
            }
        });
        url
    }

    const QUICK: Patience = Patience {
        reading: Duration::from_millis(900), writing: Duration::from_millis(900),
        ask_after: Duration::from_millis(150), ask_every: Duration::from_millis(100),
    };

    fn listen(url: &str) -> (Result<(), String>, Vec<String>, Duration) {
        let client = reqwest::Client::builder().no_proxy().connect_timeout(Duration::from_millis(400)).timeout(Duration::from_millis(1500)).build().unwrap();
        let (mut lines, mut longest) = (Vec::new(), Duration::ZERO);
        let result = tauri::async_runtime::block_on(follow(client.post(format!("{url}/chat")), Some(client.get(format!("{url}/slots"))), &QUICK, |heard| {
            match heard {
                Heard::Nothing(quiet) => longest = longest.max(quiet),
                Heard::Line(line) => {
                    lines.push(String::from_utf8_lossy(line).trim().to_owned());
                    if line.starts_with(b"fine") { return Ok(Then::Done); }
                }
            }
            Ok(Then::Writing)
        }));
        (result, lines, longest)
    }

    #[test]
    fn a_long_answer_is_heard_to_the_end() {
        // Longer than the time a whole request may take: only silence counts.
        let url = engine(|| 0, |stream| {
            stream.write_all(HEAD.as_bytes()).unwrap();
            for n in 0..12 {
                std::thread::sleep(Duration::from_millis(200));
                write!(stream, "riga {n}\n").unwrap();
            }
            stream.write_all(b"fine\n").unwrap();
        });
        let (result, lines, _) = listen(&url);
        assert_eq!((result, lines.len()), (Ok(()), 13));
    }

    #[test]
    fn a_frozen_model_is_noticed() {
        let url = engine(|| 7, |stream| {
            stream.write_all(format!("{HEAD}inizio\n").as_bytes()).unwrap();
            std::thread::sleep(Duration::from_secs(6));
        });
        let (result, lines, longest) = listen(&url);
        assert_eq!((result, lines), (Err("model_stuck".to_owned()), vec!["inizio".to_owned()]));
        assert!(longest > Duration::from_millis(500), "the interface hears about the silence: {longest:?}");
    }

    #[test]
    fn a_slow_model_that_works_is_left_alone() {
        let url = engine(|| WORK.fetch_add(1, Ordering::Relaxed), |stream| {
            std::thread::sleep(Duration::from_millis(2500));
            stream.write_all(format!("{HEAD}fine\n").as_bytes()).unwrap();
        });
        assert_eq!(listen(&url).0, Ok(()));
    }

    #[test]
    fn a_closed_engine_is_not_called_stuck() {
        let url = engine(|| 0, |stream| stream.write_all(format!("{HEAD}inizio\n").as_bytes()).unwrap());
        assert_eq!(listen(&url).0, Err("stream_closed".to_owned()));
        assert_eq!(listen("http://127.0.0.1:9").0, Err("stream_closed".to_owned()));
    }

    #[test]
    fn a_sleeping_computer_is_not_a_stuck_model() {
        assert_eq!(asleep(Duration::from_millis(400)), Duration::ZERO);
        assert_eq!(asleep(Duration::from_secs(3600)), Duration::from_secs(3600));
    }

    #[test]
    fn a_refusal_keeps_its_words() {
        let url = engine(|| 0, |stream| {
            let body = r#"{"error":{"message":"contesto pieno"}}"#;
            write!(stream, "HTTP/1.1 400 Bad Request\r\nContent-Length: {}\r\n\r\n{body}", body.len()).unwrap();
        });
        assert_eq!(listen(&url).0, Err("contesto pieno".to_owned()));
    }
}
