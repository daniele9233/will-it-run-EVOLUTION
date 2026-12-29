//! Which context window a model starts with, and what keeps it fast on the card.

use std::path::Path;

use super::runtime::LaunchConfig;

/// The person leaves the choice to Prism.
pub const AUTO: u32 = 0;
/// An agent needs at least this much: below it, part of the model goes to the processor instead.
pub const LEAST: u32 = 16_384;
/// Beyond this, reading the whole window again takes minutes.
pub const MOST: u32 = 131_072;

/// With a speed-up the window must stay comfortable, or the speed-up is not worth the memory it takes.
const LEAST_WITH_SPEED_UP: u32 = 24_576;
/// What the engine leaves free on the card (`--fit-target`).
const MARGIN_MIB: u64 = 1024;
/// With more than this still free, the engine had no reason to move a layer to the processor.
const ROOMY_MIB: f64 = 1700.0;
/// A heavier vision part is too slow on the processor: the 1.6 GB one of Muse Glimmer takes 25 seconds for a picture.
const LIGHT_VISION_MIB: u64 = 1200;
/// Headroom beyond raw weights (KV cache + `--fit-target` margin) before an oversized MoE benefits from `--moe-cache-fit`.
const MOE_CACHE_HEADROOM_MIB: f64 = 2048.0;
const MIB: u64 = 1024 * 1024;

pub fn requested(asked: Option<u32>) -> u32 {
    asked.filter(|size| *size != AUTO).map_or(AUTO, |size| size.clamp(4096, 262_144))
}

/// The window to start with. `plan` is what the memory planner allows, up to `MOST` for an automatic window.
pub fn planned(asked: u32, plan: Option<u32>) -> u32 {
    if asked == AUTO {
        // Without a card the planner stays low, while the engine would take the whole window of the model.
        return if plan.is_some_and(|size| size > LEAST) { AUTO } else { LEAST };
    }
    // The engine splits the model by itself: a plan never cuts below what a long answer needs.
    plan.unwrap_or(asked).max(asked.min(LEAST))
}

/// The window the chat can count on, from what the engine says it has.
pub fn granted(asked: u32, actual: Option<u32>, started_with: u32) -> u32 {
    let size = actual.unwrap_or(started_with);
    if asked == AUTO { size.min(MOST) } else { size }
}

/// Models with built-in acceleration (MTP) carry it in their name. Same rule as `prism_core/autotune.py`.
pub fn has_mtp(model: &Path) -> bool {
    model.file_stem().and_then(|name| name.to_str()).is_some_and(|name| {
        let name = name.to_ascii_lowercase();
        name.contains("-mtp") || name.contains("_mtp")
    })
}

/// Whether the vision part should leave the card to the model. A picture then takes 4 to 8 seconds instead of one,
/// but on a 16 GB card the window of a 27B goes from 31K to 58K and the one of Qwen4 35B from 25K to 98K.
pub fn vision_in_ram(asked: u32, free_mib: Option<f64>, model: u64, projector: u64) -> bool {
    (asked == AUTO || asked > LEAST)
        && projector / MIB <= LIGHT_VISION_MIB
        && free_mib.is_some_and(|free| ((model + projector) / MIB) as f64 > free / 2.0)
}

/// Whether the model started with a speed-up still fits on the card. Otherwise it is faster without.
pub fn speed_up_pays(cfg: &LaunchConfig, actual: Option<u32>, free_mib: Option<f64>) -> bool {
    if cfg.ctx_size == AUTO {
        // At the smallest window the engine starts moving the model to the processor.
        actual.is_some_and(|size| size > LEAST_WITH_SPEED_UP)
    } else {
        free_mib.is_some_and(|free| free >= ROOMY_MIB)
    }
}

/// Whether an oversized MoE GGUF should enable llama.cpp's dynamic LRU GPU expert cache (`--moe-cache-fit`).
/// Dense models and small MoEs that comfortably fit in VRAM leave the flag off; on platforms without
/// NVIDIA VRAM telemetry (AMD Vulkan, macOS Metal, Linux) MoE models delegate the fit check to llama.cpp.
pub fn use_moe_cache_fit(is_moe: bool, gpu_layers: &str, model_bytes: Option<u64>, free_mib: Option<f64>) -> bool {
    if !is_moe || gpu_layers != "auto" {
        return false;
    }
    match (model_bytes, free_mib) {
        (Some(bytes), Some(free)) => (bytes as f64 / MIB as f64) + MOE_CACHE_HEADROOM_MIB >= free,
        _ => true,
    }
}

/// The options for the window and for how much of the model goes on the card.
pub fn engine_args(cfg: &LaunchConfig) -> Vec<String> {
    let mut args = Vec::new();
    if cfg.ctx_size != AUTO {
        args.extend(["--ctx-size".to_owned(), cfg.ctx_size.to_string()]);
    }
    if cfg.gpu_layers != "auto" {
        args.extend(["--n-gpu-layers", &cfg.gpu_layers, "--fit", "off"].map(str::to_owned));
        return args;
    }
    let least = match cfg.ctx_size {
        AUTO if cfg.spec_type == "none" => LEAST,
        AUTO => LEAST_WITH_SPEED_UP,
        size => size.min(8192),
    };
    args.extend(["--fit", "on", "--fit-ctx", &least.to_string()].map(str::to_owned));
    if cfg.moe_cache_fit {
        // Hand llama-server's default 8 GiB RAM prompt-cache budget (`--cache-ram`) back to
        // `--moe-cache-host-mib` so oversized MoEs pin their experts in RAM instead of thrashing SSD.
        args.extend(["--moe-cache-fit", "--cache-ram", "0"].map(str::to_owned));
    }
    if let Some(draft) = cfg.draft_model.as_deref().filter(|_| cfg.ctx_size == AUTO) {
        // The engine does not count the draft model: a quarter more than its file covers its own window.
        let size = draft.metadata().map_or(0, |info| info.len()) / MIB;
        args.extend(["--fit-target".to_owned(), (MARGIN_MIB + size * 5 / 4).to_string()]);
    }
    args
}

#[cfg(test)]
mod tests {
    use super::*;

    fn config(ctx_size: u32, spec_type: &str) -> LaunchConfig {
        LaunchConfig {
            gpu_layers: "auto".into(), kv_cache: "q8_0".into(), flash_attn: "auto".into(), ctx_size,
            draft_model: None, spec_type: spec_type.into(), spec_draft_n_max: 4, from_autotune: false,
            vision_in_ram: false, moe_cache_fit: false,
        }
    }

    #[test]
    fn nothing_or_zero_leaves_the_choice_to_prism() {
        assert_eq!(requested(None), AUTO);
        assert_eq!(requested(Some(0)), AUTO);
        assert_eq!(requested(Some(100)), 4096);
        assert_eq!(requested(Some(32_768)), 32_768);
        assert_eq!(requested(Some(9_000_000)), 262_144);
    }

    #[test]
    fn the_engine_chooses_the_window_only_where_there_is_a_card() {
        assert_eq!(planned(AUTO, Some(131_072)), AUTO);
        assert_eq!(planned(AUTO, Some(16_384)), LEAST, "without a card the engine would take all the memory of the computer");
        assert_eq!(planned(AUTO, None), LEAST);
        // A window chosen by the person is respected as before.
        assert_eq!(planned(65_536, Some(65_536)), 65_536);
        assert_eq!(planned(65_536, Some(4096)), 16_384);
        assert_eq!(planned(8192, Some(4096)), 8192);
        assert_eq!(planned(65_536, None), 65_536);
    }

    #[test]
    fn the_automatic_window_is_left_to_the_engine() {
        let args = engine_args(&config(AUTO, "none")).join(" ");
        assert_eq!(args, "--fit on --fit-ctx 16384");
        assert_eq!(engine_args(&config(AUTO, "draft-mtp")).join(" "), "--fit on --fit-ctx 24576");
        assert_eq!(engine_args(&config(65_536, "none")).join(" "), "--ctx-size 65536 --fit on --fit-ctx 8192");
        assert_eq!(engine_args(&config(4096, "none")).join(" "), "--ctx-size 4096 --fit on --fit-ctx 4096");
        let tuned = LaunchConfig { gpu_layers: "36".into(), ..config(32_768, "none") };
        assert_eq!(engine_args(&tuned).join(" "), "--ctx-size 32768 --n-gpu-layers 36 --fit off");
    }

    #[test]
    fn the_engine_does_not_count_the_draft_so_its_memory_is_set_aside() {
        let draft = std::env::temp_dir().join(format!("prism-draft-{}.gguf", uuid::Uuid::new_v4().simple()));
        std::fs::write(&draft, vec![0u8; 8 * 1024 * 1024]).unwrap();
        let cfg = LaunchConfig { draft_model: Some(draft.clone()), ..config(AUTO, "draft-dflash") };
        assert_eq!(engine_args(&cfg).join(" "), "--fit on --fit-ctx 24576 --fit-target 1034");
        std::fs::remove_file(draft).unwrap();
    }

    #[test]
    fn a_fixed_number_of_layers_needs_a_fixed_window() {
        let cfg = LaunchConfig { gpu_layers: "all".into(), ..config(AUTO, "none") }.sanitized();
        assert_eq!(cfg.ctx_size, LEAST);
        assert_eq!(config(AUTO, "none").sanitized().ctx_size, AUTO);
        assert!(config(AUTO, "none").summary().contains("Ctx auto"));
    }

    #[test]
    fn the_window_told_to_the_chat_is_the_real_one_up_to_what_stays_quick() {
        assert_eq!(granted(AUTO, Some(57_856), LEAST), 57_856);
        assert_eq!(granted(AUTO, Some(284_416), LEAST), MOST);
        assert_eq!(granted(AUTO, None, LEAST), LEAST);
        // An engine that does not say its window has the one it was started with.
        assert_eq!(granted(AUTO, None, 32_768), 32_768);
        assert_eq!(granted(262_144, Some(262_144), 262_144), 262_144);
        assert_eq!(granted(65_536, None, 65_536), 65_536);
    }

    #[test]
    fn the_built_in_speed_up_is_read_from_the_name() {
        assert!(has_mtp(Path::new("Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp.gguf")));
        assert!(has_mtp(Path::new("Model_MTP.Q4_K_M.gguf")));
        assert!(!has_mtp(Path::new("mtp-NemoChonk-Nano-95B.gguf")));
        assert!(!has_mtp(Path::new("Qwen4-35B-A3B-Q3_K_XXS.gguf")));
    }

    #[test]
    fn a_speed_up_that_pushes_the_model_off_the_card_does_not_pay() {
        // Automatic: at the smallest window the engine had to move part of the model to the processor.
        assert!(speed_up_pays(&config(AUTO, "draft-mtp"), Some(57_856), None));
        assert!(!speed_up_pays(&config(AUTO, "draft-mtp"), Some(24_576), Some(4857.0)));
        assert!(!speed_up_pays(&config(AUTO, "draft-mtp"), None, None));
        // Chosen by the person: the engine keeps the window and fills the card up to its margin.
        assert!(speed_up_pays(&config(32_768, "draft-mtp"), Some(32_768), Some(2564.0)));
        assert!(!speed_up_pays(&config(65_536, "draft-mtp"), Some(65_536), Some(1300.0)));
        assert!(!speed_up_pays(&config(32_768, "draft-mtp"), Some(32_768), None));
    }

    #[test]
    fn vision_leaves_the_card_to_a_model_that_fills_it() {
        const GB: u64 = 1_000_000_000;
        assert!(vision_in_ram(AUTO, Some(15_886.0), 12 * GB, GB));
        assert!(vision_in_ram(65_536, Some(15_886.0), 12 * GB, GB));
        assert!(!vision_in_ram(16_384, Some(15_886.0), 12 * GB, GB), "there is room for both");
        assert!(!vision_in_ram(AUTO, Some(15_886.0), 5 * GB, GB), "a small model leaves room");
        assert!(!vision_in_ram(AUTO, None, 12 * GB, GB));
        assert!(!vision_in_ram(AUTO, Some(15_886.0), 12 * GB, 1_664_293_760), "the processor would take half a minute for a picture");
    }

    #[test]
    fn oversized_moe_models_enable_dynamic_expert_cache() {
        const GIB: u64 = 1024 * 1024 * 1024;
        assert!(!use_moe_cache_fit(false, "auto", Some(29 * GIB), Some(15_000.0)), "dense models never use MoE cache");
        assert!(!use_moe_cache_fit(true, "all", Some(29 * GIB), Some(15_000.0)), "fixed layer count disables auto MoE cache");
        assert!(!use_moe_cache_fit(true, "auto", Some(6 * GIB), Some(15_000.0)), "small MoE already fits in VRAM");
        assert!(use_moe_cache_fit(true, "auto", Some(29 * GIB), Some(15_000.0)), "oversized MoE enables --moe-cache-fit");
        assert!(use_moe_cache_fit(true, "auto", Some(14 * GIB), Some(15_000.0)), "tight VRAM leaves no headroom for KV");
        assert!(use_moe_cache_fit(true, "auto", Some(29 * GIB), None), "unknown VRAM delegates fit check to llama.cpp");

        let moe_cfg = LaunchConfig { moe_cache_fit: true, ..config(32_768, "none") };
        assert_eq!(engine_args(&moe_cfg).join(" "), "--ctx-size 32768 --fit on --fit-ctx 8192 --moe-cache-fit --cache-ram 0");
        let fixed_cfg = LaunchConfig { gpu_layers: "36".into(), moe_cache_fit: true, ..config(32_768, "none") }.sanitized();
        assert_eq!(engine_args(&fixed_cfg).join(" "), "--ctx-size 32768 --n-gpu-layers 36 --fit off");
    }
}
