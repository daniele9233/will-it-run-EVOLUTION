/** Notices a text that only repeats itself. The same rules as `prism_core/watchdog.py`: both are tried on `repetition-cases.json`. */

const PROSE = 600, CODE = 6_000; // characters of pure repetition that are too many, in words and in code or data
const LONGEST_PIECE = 2_500;
const CHECK_EVERY = 160;

/** Where the first copy ends, when the end of `text` is one piece repeated for at least `span` characters and three times. */
function samePiece(text: string, span: number): number | null {
  if (text.length < span) return null;
  const mark = text.slice(-24);
  let at = text.length - 24;
  for (let tries = 0; tries < 40 && at > 0; tries++) {
    at = text.lastIndexOf(mark, at - 1);
    const size = text.length - 24 - at;
    const need = Math.max(span, 3 * size);
    if (at < 0 || size > LONGEST_PIECE || need > text.length) return null;
    const tail = text.slice(-need);
    if (tail.slice(size) === tail.slice(0, -size)) {
      let start = text.length - need;
      while (start > 0 && text[start - 1] === text[start - 1 + size]) start--;
      return start + size;
    }
  }
  return null;
}

/** How much of `text` to keep when its end only repeats itself. Null when it goes on. */
export function loopStart(text: string, code = false): number | null {
  code ||= text.split("```").length % 2 === 0;
  let same = samePiece(text, code ? CODE : PROSE);
  if (code) return same;
  if (same !== null) {
    while (same < text.length && ".!?…;:,)»\"".includes(text[same]!)) same++; // the sentence that stays is whole
    return same;
  }
  // The same line with a counter that grows.
  let from = Math.max(0, text.length - 2 * CODE);
  const counted = samePiece(text.slice(from).replace(/\d+/g, "0"), CODE);
  if (counted !== null) {
    let shorter = 0;
    for (const number of text.slice(from).matchAll(/\d+/g)) {
      if (number.index - shorter >= counted) break;
      shorter += number[0].length - 1;
    }
    return from + counted + shorter;
  }
  // A few sentences in changing order.
  from = Math.max(0, text.length - CODE);
  const last = text.slice(from).split(/[\n.!?]+/).map(piece => piece.trim())
    .filter(piece => piece.length >= 15 && !piece.startsWith("|")).slice(-36);
  const different = new Set(last);
  return last.length === 36 && different.size <= 5
    ? Math.max(...[...different].map(piece => text.indexOf(piece) + piece.length)) + 1 : null;
}

/** Follows a text while it is written. */
export class Repetition {
  text = "";
  private next = CHECK_EVERY;

  constructor(private readonly code = false) {}

  /** What is worth keeping, once the text only repeats itself. */
  add(piece: string): string | null {
    this.text += piece;
    if (this.text.length < this.next) return null;
    this.next = this.text.length + CHECK_EVERY;
    const keep = loopStart(this.text, this.code);
    return keep === null ? null : this.text.slice(0, keep);
  }
}
