/** A small weighted grammar for the offline visualization. All scores and
 * vectors belong to this demonstration, with no inference or learned weights. */
export type Token = { text: string; id: number; vector: number[] };
export type Candidate = { token: Token; probability: number };
export type Step = { candidates: Candidate[]; chosen: Token };
export type Trace = { input: Token[]; steps: Step[] };

type Lang = "it" | "en";
type Row = readonly [string, string, string, string];
type Grammar = Generator<Row, void, string>;

function hash(text: string, seed = 2166136261) {
  let n = seed;
  for (let i = 0; i < text.length; i++) n = Math.imul(n ^ text.charCodeAt(i), 16777619);
  return n >>> 0;
}

function encode(text: string): Token {
  let state = hash(text);
  const id = state % 1000000;
  const vector = Array.from({ length: 8 }, () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return (state % 201 - 100) / 100;
  });
  return { text, id, vector };
}

// A token includes the spaces preceding it. Keeping trailing whitespace as a
// separate token makes the sequence lossless even while the user is typing.
const segmenter = new Intl.Segmenter("it", { granularity: "word" });
function tokenize(text: string) {
  const tokens: Token[] = [];
  let spaces = "";
  for (const { segment } of segmenter.segment(text)) {
    if (/^\s+$/u.test(segment)) spaces += segment;
    else {
      tokens.push(encode(spaces + segment));
      spaces = "";
    }
  }
  if (spaces) tokens.push(encode(spaces));
  return tokens;
}

const punctuation: Row = [".", "!", "…", "?"];
const skyIt: Row = ["blu", "limpido", "rosa", "dorato"];
const skyEn: Row = ["blue", "clear", "pink", "golden"];

function* landscape(): Grammar {
  const article = yield ["le", "i", "la", "il"];
  switch (article) {
    case "le":
      yield ["montagne", "colline", "valli", "cime"];
      yield ["innevate", "lontane", "silenziose", "dorate"];
      break;
    case "i":
      yield ["boschi", "monti", "prati", "tetti"];
      yield ["lontani", "silenziosi", "dorati", "illuminati"];
      break;
    case "la":
      yield ["valle", "costa", "città", "foresta"];
      yield ["silenziosa", "lontana", "illuminata", "addormentata"];
      break;
    default:
      yield ["mare", "lago", "bosco", "villaggio"];
      yield ["tranquillo", "lontano", "silenzioso", "illuminato"];
  }
}

function* story(it: boolean): Generator<Row, void, unknown> {
  if (it) {
    yield ["una", "la", "ogni", "quella"];
    yield ["luce", "stella", "voce", "scia"];
    yield ["attraversa", "sfiora", "raggiunge", "percorre"];
    yield ["la", "una", "ogni", "quella"];
    yield ["valle", "città", "foresta", "strada"];
  } else {
    yield ["a", "the", "one", "this"];
    yield ["light", "voice", "whisper", "shadow"];
    yield ["crosses", "reaches", "fills", "touches"];
    yield ["the", "a", "each", "our"];
    yield ["valley", "city", "forest", "village"];
  }
}

// Each of these alternatives starts an arithmetic expression. A plain
// expression is also valid when the prompt contains no function signature.
function* code(prompt: string): Grammar {
  const match = /def\s+\w+\s*\(\s*([a-zA-Z_]\w*)\s*,\s*([a-zA-Z_]\w*)\s*\)\s*:\s*$/u.exec(prompt);
  if (match && match[1] !== match[2]) {
    const [, a, b] = match;
    yield ["\n    return", "\n    yield", "\n    assert", "\n    -"];
    yield [a!, b!, "7", "4"];
    yield ["+", "*", "-", "/"];
    yield [b!, a!, "5", "8"];
    const suffix = yield ["\n", "+", "*", "-"];
    if (suffix) yield ["2", "1", "3", "7"];
  } else {
    yield ["\n2", "\n3", "\n7", "\n4"];
    yield ["+", "*", "-", "/"];
    yield ["3", "2", "5", "8"];
    yield ["*", "+", "-", "/"];
    yield ["4", "5", "6", "7"];
  }
}

function* capital(it: boolean): Grammar {
  const first = yield it ? ["Roma", "la", "una", "quella"] : ["Rome", "the", "a", "that"];
  if (first === "Roma" || first === "Rome") {
    yield [",", "—", "…", "."];
    yield it ? ["la", "una", "questa", "quella"] : ["the", "a", "this", "that"];
  } else {
    yield it ? ["splendida", "storica", "antica", "bellissima"] : ["beautiful", "historic", "ancient", "great"];
  }
  if (it) {
    yield ["città", "metropoli", "capitale", "località"];
    yield ["eterna", "italiana", "millenaria", "mediterranea"];
  } else {
    yield ["eternal", "Italian", "ancient", "Mediterranean"];
    yield ["city", "capital", "metropolis", "town"];
  }
}

function* summary(it: boolean): Grammar {
  if (it) {
    yield ["il", "un", "questo", "quel"];
    yield ["testo", "racconto", "brano", "passaggio"];
    yield ["descrive", "racconta", "presenta", "illustra"];
    yield ["un", "il", "questo", "quel"];
    yield ["viaggio", "percorso", "progetto", "cambiamento"];
  } else {
    yield ["the", "a", "this", "that"];
    yield ["story", "text", "passage", "chapter"];
    yield ["describes", "presents", "illustrates", "explores"];
    yield ["a", "the", "this", "that"];
    yield ["journey", "project", "process", "change"];
  }
}

function* greeting(it: boolean): Grammar {
  if (it) {
    yield ["Sto", "Tutto", "Va", "Sempre"];
    yield ["molto", "davvero", "piuttosto", "proprio"];
    yield ["bene", "tranquillo", "meglio", "male"];
    yield [",", "!", ".", "…"];
    yield ["grazie", "sai", "oggi", "finalmente"];
  } else {
    yield ["I’m", "Feeling", "Doing", "All"];
    yield ["very", "really", "quite", "pretty"];
    yield ["well", "fine", "good", "happy"];
    yield [",", "!", ".", "…"];
    yield ["thanks", "today", "finally", "indeed"];
  }
}

function* explanation(it: boolean): Grammar {
  if (it) {
    yield ["Un", "Il", "Questo", "Ogni"];
    yield ["modello", "sistema", "decoder", "programma"];
    yield ["prevede", "stima", "calcola", "sceglie"];
    yield ["il", "un", "ogni", "quel"];
    yield ["token", "frammento", "simbolo", "termine"];
    yield ["successivo", "seguente", "probabile", "previsto"];
  } else {
    yield ["The", "A", "This", "Each"];
    yield ["model", "system", "decoder", "program"];
    yield ["predicts", "estimates", "computes", "chooses"];
    yield ["the", "a", "each", "one"];
    yield ["next", "following", "likely", "probable"];
    yield ["token", "fragment", "symbol", "word"];
  }
}

// The state chooses a small vocabulary using the prompt suffix. Branching
// grammars also inspect previously emitted words to preserve e.g. agreement.
function* sentences(context: string, it: boolean): Grammar {
  if (/(?:il )?cielo è$|(?:the )?sky is$/u.test(context)) {
    if (it) {
      yield skyIt;
      yield ["sopra", "oltre", "dietro", "tra"];
      yield* landscape();
    } else {
      yield skyEn;
      yield ["above", "over", "beyond", "behind"];
      yield ["the", "those", "these", "our"];
      yield ["snowy", "distant", "silent", "green"];
      yield ["mountains", "hills", "peaks", "valleys"];
    }
  } else if (/capitale (?:d['’]italia|italiana) è$|capital of italy is$/u.test(context)) {
    yield* capital(it);
  } else if (/\b(?:riassumi|riassunto|sintesi|summary|summarize)\b/u.test(context)) {
    if (!/[:.,!?…]$/u.test(context)) yield [":", "—", ",", "…"];
    yield* summary(it);
  } else if (/\b(?:come stai|how are you)\b/u.test(context)) {
    if (!/[.!?…]$/u.test(context)) yield ["?", "!", ".", "…"];
    yield* greeting(it);
  } else if (/\b(?:llm|language model|modello linguistico)\b/u.test(context)) {
    if (!/[.!?:…]$/u.test(context)) yield [":", "?", ".", "…"];
    yield* explanation(it);
  } else if (/silenzio della notte$|silence of the night$/u.test(context)) {
    yield* story(it);
  } else {
    // Unrecognized prompts receive a visibly prompt-dependent story fragment.
    if (context && !/[.!?:…]$/u.test(context)) yield [":", ",", "—", "…"];
    let seed = hash(context);
    for (const row of story(it)) {
      const [a, b, c, d] = row;
      const variants: Row[] = [[a, b, c, d], [b, c, d, a], [c, d, a, b], [d, a, b, c]];
      yield variants[seed % 4]!;
      seed >>>= 2;
    }
  }
  yield punctuation;
}

const weights = [
  [64, 21, 10, 5], [56, 23, 14, 7], [47, 26, 16, 11],
  [73, 15, 8, 4], [83, 9, 5, 3], [59, 20, 13, 8],
] as const;

export function simulate(prompt: string, lang: Lang, choices: string[] = []): Trace {
  const input = tokenize(prompt);
  const context = prompt.trim().toLowerCase().normalize("NFC").replace(/\s+/g, " ");
  const coding = /\b(?:python|javascript|codice|code|function|def)\b/u.test(context);
  const it = /sky is$|italy is$|silence of the night$|how are you|language model|how does/u.test(context) ? false
    : /cielo è$|italia(?:na)? è$|silenzio della notte$|come stai|modello linguistico|come funziona/u.test(context) ? true
    : lang === "it";
  const grammar = coding ? code(prompt) : sentences(context, it);
  let seed = hash(prompt);
  let offset = 0;
  let capitalized = !coding && (!context || /[.!?…]$/u.test(context));
  let space = prompt.length > 0 && !/\s$/u.test(prompt);
  const steps: Step[] = [];

  for (let next = grammar.next(); !next.done;) {
    const row = next.value;
    const scores = weights[seed % weights.length]!;
    const candidates = scores.map((score, i) => {
      const piece = row[(i + offset) % row.length]!;
      const word = capitalized ? piece.charAt(0).toUpperCase() + piece.slice(1) : piece;
      const prefix = space && !/^[\s,.:;?!…]/u.test(word) ? " " : "";
      return { token: encode(prefix + word), probability: score / 100 };
    });
    const requested = choices[steps.length];
    const chosen = candidates.find(({ token }) => token.text === requested)?.token ?? candidates[0]!.token;
    steps.push({ candidates, chosen });
    seed = hash(chosen.text, seed);
    offset = candidates.findIndex(c => c.token === chosen);
    capitalized = !coding && /[.!?…]$/u.test(chosen.text);
    space = !/\s$/u.test(chosen.text);
    next = grammar.next(chosen.text.trim());
  }
  return { input, steps };
}