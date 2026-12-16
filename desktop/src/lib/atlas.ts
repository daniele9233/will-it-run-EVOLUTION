import { t } from "./i18n";

export type Vertex = {
  id: number;
  label: string;
  group: number;
  kind: string;
  neighbors: number[];
  level: number;
};
export type Cluster = { label: string; color: string };
export type Atlas = { nodes: Vertex[]; groups: Cluster[]; edges: [number, number][] };

// Fictional codebase for the offline viewer. Each row describes a source file,
// followed by its calls in pipeline order. A signature is "function arg arg …".
// These identifiers stay in code form in both languages.
type Signature = `${string} ${string} ${string}`;
type FileSpec = [string, Signature, ...Signature[]];
type ModuleSpec = Cluster & { root: string; files: FileSpec[] };

function exampleProject(): ModuleSpec[] {
  return [
    {
      label: t("Transformer"), color: "#a6d17c", root: "transformer",
      files: [
        ["attention", "score_heads query key", "mask_logits scores mask", "aggregate_values weights value", "merge_heads output head_dim"],
        ["decoder_layer", "run_decoder hidden_state position", "route_attention heads cache", "combine_branches residual update"],
        ["multi_query", "group_heads queries groups", "share_keys key batch_size", "repeat_values value head_count"],
        ["causal_mask", "build_mask context_length window", "apply_padding padding length", "trim_context mask offset"],
        ["rotary", "build_frequencies base head_dim", "rotate_pairs coordinates angle", "apply_rope query position"],
        ["feed_forward", "expand_hidden hidden_state width", "activate_gate gate activation", "project_down intermediate output_dim"],
        ["residual", "skip_connection residual update", "scale_branch branch gain", "blend_states hidden_state shortcut"],
        ["normalization", "mean_square hidden_state axis", "rms_norm variance epsilon", "scale_features normalized weights"],
        ["kv_cache", "reserve_pages capacity page_size", "store_keys key position", "store_values value offset", "evict_window cache window"],
        ["experts", "route_experts hidden_state router", "dispatch_tokens expert_ids batch", "combine_experts outputs weights"],
        ["lm_head", "tie_weights input_table output_table", "project_logits hidden_state vocabulary", "slice_last logits sequence_length"],
      ],
    },
    {
      label: t("Tokenizer"), color: "#e09bb6", root: "tokenizer",
      files: [
        ["encoding", "encode text vocabulary", "assign_ids pieces offsets", "pack_tokens token_ids padding"],
        ["text_normalizer", "normalize_text text unicode_form", "fold_case locale alphabet", "restore_spaces whitespace prefix"],
        ["byte_pairs", "split_bytes text alphabet", "rank_pairs symbols ranks", "merge_pairs pair positions", "collect_pieces spans offsets"],
        ["vocabulary", "load_vocab tokens ranks", "lookup_token piece token_map", "resolve_unknown fallback bytes"],
        ["pretokenizer", "split_words text pattern", "split_symbols punctuation digits", "mark_boundaries spans offsets"],
        ["special_tokens", "register_special token_ids symbols", "insert_bos sequence start_id", "append_eos tokens end_id"],
        ["chat_template", "format_turn role content", "join_messages messages separator", "append_prefix template assistant_tag"],
        ["detokenizer", "decode token_ids vocabulary", "join_pieces pieces separator", "restore_unicode bytes replacement"],
        ["token_stream", "open_stream encoding pending", "consume_piece token_id buffer", "flush_text suffix callback"],
      ],
    },
    {
      label: t("Embeddings"), color: "#87bdde", root: "embeddings",
      files: [
        ["lookup", "index_table token_ids vocabulary", "gather_rows table indices", "embed_tokens rows dimension"],
        ["position", "position_ids sequence offset", "encode_positions indices frequencies", "mix_positions vectors position_ids"],
        ["projection", "init_projection input_dim output_dim", "map_features vectors weights", "shift_origin projected bias"],
        ["pooling", "apply_mask vectors attention_mask", "mean_pool hidden_state axis", "last_token lengths indices"],
        ["vector_norm", "l2_norm vector epsilon", "normalize_rows rows scale", "clip_features values threshold"],
        ["similarity", "dot_product query vector", "cosine_score lhs rhs", "pairwise_distance vectors metric"],
        ["multimodal", "embed_patches patches image_encoder", "embed_frames frames temporal_axis", "fuse_embeddings vectors modalities"],
        ["sentence_encoder", "segment_sentences text language", "pad_sentences sequences lengths", "embed_sentence batch pooling"],
        ["vector_table", "allocate_table capacity dimension", "fill_rows rows weights", "compress_table vectors precision"],
        ["segment_embedding", "assign_segments boundaries sequence", "embed_segments ids table", "blend_segments vectors segment_ids"],
      ],
    },
    {
      label: t("Sampling"), color: "#d8a066", root: "sampling",
      files: [
        ["softmax", "center_logits logits maximum", "exponentiate centered axis", "normalize_scores scores total"],
        ["temperature", "scale_logits logits temperature", "cool_distribution decay step", "measure_entropy probabilities axis"],
        ["top_k", "rank_tokens scores token_ids", "keep_best count ranks", "mask_tail logits threshold"],
        ["nucleus", "sort_probs probabilities ranks", "accumulate_mass sorted_probs axis", "retain_nucleus cumulative top_p"],
        ["penalties", "penalize_repeats history penalty", "count_occurrences tokens window", "apply_bias logits frequency"],
        ["random_state", "init_seed seed stream", "next_uniform generator shape", "sample_categorical probabilities draw"],
        ["beam_search", "expand_beams hypotheses scores", "prune_beams width lengths", "select_sequence candidates penalty"],
        ["stop_rules", "check_eos token_id end_id", "match_suffix history stop_words", "check_limit step max_tokens"],
        ["generation", "prefill prompt cache", "predict_next logits history", "append_token token_id sequence", "resume_decode position context"],
      ],
    },
    {
      label: t("Memory"), color: "#b59bdc", root: "memory",
      files: [
        ["projects", "open_project project_id workspace", "list_documents roots filters", "close_project handle policy"],
        ["conversation", "start_session project_id title", "record_turn role content", "read_history session_id limit"],
        ["documents", "parse_document path encoding", "extract_text source format", "load_sections headings paragraphs"],
        ["chunking", "split_document text chunk_size", "overlap_chunks spans overlap", "identify_chunk document_id position"],
        ["summaries", "condense_turns history token_budget", "merge_summaries previous current", "refresh_summary session_id timestamp"],
        ["notebook", "write_note body tags", "link_notes source_id target_id", "find_notes query project_id"],
        ["timeline", "record_event timestamp category", "sort_events entries order", "window_events start end"],
        ["facts", "extract_facts text template", "link_evidence fact_id document_id", "recall_facts query scope"],
        ["snapshots", "capture_state project_id revision", "compare_snapshots before after", "restore_snapshot snapshot_id target"],
        ["context", "estimate_cost tokens overhead", "select_memories results budget", "assemble_context history prompt"],
      ],
    },
    {
      label: t("Images"), color: "#76c6b7", root: "images",
      files: [
        ["patches", "split_patches pixels stride", "flatten_patch channels patch_size", "project_patches patches weights"],
        ["vision_encoder", "resize_image pixels resolution", "normalize_pixels mean std", "encode_image patches attention_mask"],
        ["latents", "encode_latents image encoder", "sample_noise seed shape", "decode_latents latent decoder"],
        ["diffusion", "prepare_noise latent timestep", "estimate_noise sample conditioning", "denoise_step prediction schedule", "update_latent residual step_size"],
        ["schedule", "make_timesteps steps spacing", "compute_sigmas minimum maximum", "interpolate_sigma timestep coefficients"],
        ["conditioning", "encode_prompt text tokenizer", "align_reference image mask", "combine_conditions vectors guidance"],
        ["inpaint", "prepare_mask mask feather", "replace_region latent noise", "blend_edges foreground background"],
        ["upscale", "tile_image pixels overlap", "enlarge_tile tile factor", "stitch_tiles tiles bounds"],
        ["color_space", "convert_rgb channels profile", "linearize_pixels pixels gamma", "map_tones luminance exposure"],
        ["gallery", "make_thumbnail image resolution", "read_metadata source fields", "filter_images tags date"],
      ],
    },
    {
      label: t("Videos"), color: "#db897b", root: "video",
      files: [
        ["frames", "read_frames clip frame_rate", "sample_frames stride duration", "decode_frame timestamp stream"],
        ["keyframes", "set_keyframe image position", "sort_keyframes frames order", "interpolate_keys start end"],
        ["motion", "detect_motion frames window", "estimate_flow source target", "warp_frame image displacement"],
        ["temporal", "encode_time timestamp frequencies", "attend_frames queries keys", "pool_frames vectors mask"],
        ["storyboard", "add_shot prompt duration", "sequence_shots shots timeline", "cut_scene clip position"],
        ["render", "allocate_frames resolution frame_count", "synthesize_frame latent conditioning", "compose_clip frames frame_rate"],
        ["transitions", "fade_frame image alpha", "cross_dissolve previous current", "ease_curve progress duration"],
        ["timeline_view", "seek_frame position frame_rate", "trim_range start end", "draw_playhead timestamp scale"],
        ["playback", "load_clip stream codec", "advance_frame position speed", "pause_clip timestamp buffer"],
        ["muxer", "configure_output codec resolution", "encode_frames frames bitrate", "finalize_video stream duration"],
      ],
    },
    {
      label: t("Interface"), color: "#98a7dd", root: "interface",
      files: [
        ["navigation", "open_section page route", "show_palette entries query", "bind_shortcut key action"],
        ["composer", "edit_prompt text selection", "insert_attachment media position", "preview_draft prompt files"],
        ["attachments", "choose_files formats multiple", "preview_file item viewport", "remove_item files index"],
        ["network_view", "project_layers camera layers", "draw_fibers paths colors", "pick_layer pointer bounds"],
        ["graph_view", "layout_nodes nodes edges", "focus_node selection zoom", "trace_path start end"],
        ["inspector", "show_details item fields", "draw_signal samples scale", "filter_groups groups selection"],
        ["transport", "toggle_play state clock", "seek_step position duration", "update_progress elapsed total"],
        ["typography", "measure_text text font", "raster_glyph glyph grid", "render_title caption baseline"],
        ["theme", "load_palette colors contrast", "set_accent hue intensity", "paint_surface background opacity"],
        ["localization", "detect_locale language region", "lookup_label key catalog", "format_label template values"],
      ],
    },
    {
      label: t("Runtime"), color: "#d5be88", root: "runtime",
      files: [
        ["scheduler", "enqueue_task task priority", "sort_queue queue deadline", "dispatch_batch requests device"],
        ["allocator", "reserve_memory size alignment", "allocate_tensor shape dtype", "release_pages pool handles"],
        ["weights", "read_manifest path format", "load_weights tensors device", "map_layers layers placement"],
        ["quantization", "estimate_range weights axis", "quantize_tensor tensor bits", "dequantize_values values scale"],
        ["batching", "group_requests requests length", "make_batch sequences padding", "split_outputs outputs offsets"],
        ["execution", "prepare_inputs batch device", "forward_pass tokens cache", "return_logits outputs index"],
        ["kernels", "choose_kernel operation dtype", "bind_buffers inputs outputs", "run_kernel workgroup device"],
        ["profiling", "start_timer clock event", "measure_latency start finish", "record_duration task elapsed"],
        ["devices", "list_devices backend filters", "inspect_device device limits", "select_device memory precision"],
        ["sessions", "init_session model options", "stream_output tokens callback", "end_session handle queue"],
      ],
    },
    {
      label: t("Retrieval"), color: "#a1c1a8", root: "retrieval",
      files: [
        ["vector_index", "build_index vectors metric", "insert_vector key embedding", "query_index query limit"],
        ["inverted_index", "index_terms documents analyzer", "postings_for term shard", "merge_postings lists weights"],
        ["bm25", "term_frequency terms counts", "inverse_frequency corpus documents", "score_document query length"],
        ["nearest", "find_neighbors query index", "compute_distance vector metric", "trim_neighbors results limit"],
        ["hybrid_search", "search_text query filters", "search_vectors embedding index", "fuse_ranks lexical semantic"],
        ["reranker", "pair_query query candidates", "score_pairs pairs weights", "rerank_results scores limit"],
        ["filters", "filter_scope project_id documents", "filter_tags tags operator", "filter_time start end"],
        ["citations", "match_sources results spans", "attach_citation document_id offset", "format_reference title page"],
        ["query_parser", "parse_query text language", "extract_terms tokens stopwords", "expand_synonyms terms dictionary"],
        ["evidence", "select_passages scores threshold", "merge_spans ranges source", "pack_context passages budget"],
      ],
    },
  ];
}

// Links between subsystems in the illustrative project. Each dependency joins
// the two files and the hand-off from the last call to the next entry point.
const handoffs: [string, string][] = [
  ["encoding", "lookup"], ["encoding", "inverted_index"], ["encoding", "batching"],
  ["position", "rotary"], ["lookup", "decoder_layer"], ["lookup", "lm_head"],
  ["projection", "attention"], ["lm_head", "temperature"], ["lm_head", "softmax"],
  ["attention", "softmax"], ["generation", "kv_cache"], ["generation", "detokenizer"],
  ["generation", "conversation"], ["generation", "execution"], ["generation", "composer"],
  ["detokenizer", "transport"], ["conversation", "chat_template"], ["context", "chat_template"],
  ["documents", "inverted_index"], ["chunking", "sentence_encoder"], ["notebook", "filters"],
  ["facts", "citations"], ["evidence", "context"], ["sentence_encoder", "vector_index"],
  ["similarity", "nearest"], ["query_parser", "pretokenizer"], ["vector_table", "quantization"],
  ["patches", "multimodal"], ["vision_encoder", "multimodal"], ["temporal", "multimodal"],
  ["attention", "temporal"], ["motion", "latents"], ["frames", "vision_encoder"],
  ["gallery", "keyframes"], ["conditioning", "storyboard"], ["diffusion", "render"],
  ["upscale", "render"], ["conditioning", "encoding"], ["attachments", "gallery"],
  ["attachments", "frames"], ["composer", "chat_template"], ["composer", "conditioning"],
  ["composer", "context"], ["playback", "transport"], ["network_view", "decoder_layer"],
  ["graph_view", "projects"], ["inspector", "profiling"], ["sessions", "conversation"],
  ["execution", "decoder_layer"], ["execution", "feed_forward"], ["allocator", "kv_cache"],
  ["weights", "projection"], ["batching", "causal_mask"], ["stop_rules", "special_tokens"],
  ["token_stream", "sessions"], ["reranker", "similarity"], ["vision_encoder", "projection"],
];

export function createAtlas(): Atlas {
  const nodes: Vertex[] = [];
  const groups: Cluster[] = [];
  const edges: [number, number][] = [];
  const files = new Map<string, { root: number; file: number; first: number; last: number }>();
  const kinds = [t("Module"), t("File"), t("Function"), t("Parameter")];

  function link(a: number, b: number) {
    if (a === b || nodes[a]!.neighbors.includes(b)) return;
    edges.push(a < b ? [a, b] : [b, a]);
    nodes[a]!.neighbors.push(b);
    nodes[b]!.neighbors.push(a);
  }

  function add(label: string, level: number, group: number, parent?: number) {
    const id = nodes.length;
    nodes.push({ id, label, group, level, kind: kinds[level]!, neighbors: [] });
    if (parent !== undefined) link(parent, id);
    return id;
  }

  for (const spec of exampleProject()) {
    const group = groups.length;
    groups.push({ label: spec.label, color: spec.color });
    const root = add(spec.root + ".py", 0, group);
    const previousUse = new Map<string, number>();
    for (const [name, ...calls] of spec.files) {
      const file = add(name + ".py", 1, group, root);
      const first = nodes.length;
      const fields = new Map<string, number>();
      let last = file;
      for (const signature of calls) {
        const [fn, ...args] = signature.split(" ");
        const call = add(fn + "()", 2, group, file);
        link(root, call);
        link(last, call);
        last = call;
        for (const arg of args) {
          let field = fields.get(arg);
          if (field === undefined) {
            field = add(name + "." + arg, 3, group, call);
            fields.set(arg, field);
            link(file, field);
            const prior = previousUse.get(arg);
            if (prior !== undefined) link(prior, field);
            previousUse.set(arg, field);
          } else {
            link(call, field);
          }
        }
      }
      files.set(name, { root, file, first, last });
    }
  }

  for (const [source, target] of handoffs) {
    const a = files.get(source)!;
    const b = files.get(target)!;
    link(a.root, b.root);
    link(a.file, b.file);
    link(a.last, b.first);
  }

  // Keep the immediate parent first for the viewer's hierarchy layout.
  for (const node of nodes) {
    const parent = node.level ? node.neighbors[0] : undefined;
    node.neighbors.sort((a, b) => {
      if (a === b) return 0;
      if (a === parent) return -1;
      if (b === parent) return 1;
      return nodes[b]!.neighbors.length - nodes[a]!.neighbors.length || a - b;
    });
  }
  return { nodes, groups, edges };
}

/** Shortest unweighted path through visible groups, including the endpoints. */
export function shortestPath(atlas: Atlas, from: number, to: number, hidden: Set<number>): number[] {
  const { nodes } = atlas;
  const start = nodes[from], end = nodes[to];
  if (!start || !end || hidden.has(start.group) || hidden.has(end.group)) return [];
  const parent = new Int32Array(nodes.length).fill(-1);
  parent[from] = from;
  const queue = [from];
  for (let i = 0; i < queue.length; i++) {
    const id = queue[i]!;
    if (id === to) {
      const path = [id];
      for (let n = id; n !== from; n = parent[n]!) path.push(parent[n]!);
      return path.reverse();
    }
    for (const next of nodes[id]!.neighbors) {
      if (parent[next] !== -1 || hidden.has(nodes[next]!.group)) continue;
      parent[next] = id;
      queue.push(next);
    }
  }
  return [];
}
