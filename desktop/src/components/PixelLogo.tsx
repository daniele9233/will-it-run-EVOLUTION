// Both the static SVGs and the moving particles use the same integer grid.
type Cell = readonly [number, number];

function raster(width: number, height: number, ink: (x: number, y: number) => boolean) {
  const cells: Cell[] = [];
  let path = "";
  for (let y = 0; y < height; y++) {
    let x = 0;
    while (x < width) {
      if (!ink(x, y)) { x++; continue; }
      const start = x;
      do { cells.push([x++, y]); } while (x < width && ink(x, y));
      path += `M${start} ${y}H${x}v1H${start}Z`;
    }
  }
  return { viewBox: `0 0 ${width} ${height}`, path, cells, width };
}

// Three fine pixels to a check. The top six rows cut holes in the slopes.
// The others break the foot of the mark into individual checks.
const snow = [
  "...................#..............................",
  "...............#..#..#............................",
  ".............#...#..#........#..#..#..............",
  ".........#.#..#.#..#.....#..#..#.....#.#..........",
  "........#....#...##....#...#.#...#.#...#.#........",
  "..........#.#.#.##....#.#...#.#.#.#.##..#.#.......",
];
const foothills = [
  "......#.#.#.#.#.#....##.#.#.#.#...##.#.####.#.....",
  ".....#.#.#...#.#....#.##.#.#.#......#.#.#.##.#....",
  "....#.#.#.#.#.#....##.#.#.#.#..#...#.#.#.#..#.#...",
  "...#.#.#.#...#....#..#.#...#.#......#.#.#.#..#.#..",
  "..#.#.#.#..#.....#..#.#.##..#............#.#..#.#.",
  "...#.#.#..........#..#.#...#...........#.....#.#.#",
  "..#.................#.......................#.....",
  "#..#..#................#........................#.",
];

export const peaks = raster(150, 80, (x, y) => {
  const row = Math.floor((y - 38) / 3);
  const col = Math.floor(x / 3);
  if (y >= 56) return foothills[row - 6]?.[col] === "#";
  if (snow[row]?.[col] === "#") return false;
  const left = Math.abs(x - 62) <= 0.84 * y + 0.45 && x < 104.7 - 0.85 * y;
  const right = Math.abs(x - 98) <= 0.855 * (y - 14) + 0.45;
  return left || right;
});

const sShape = [
  ".......########......", "....#############....",
  "...################..", "..######.....#######.",
  ".#####.........######", ".####............###.",
  ".####.............#..", ".####................",
  ".####................", ".####................",
  ".####................", ".#####...............",
  "..######.............", "...########..........",
  "....###########......", ".....############....",
  "........###########..", "............########.",
  "...............#####.", "................#####",
  ".................####", ".................####",
  ".................####", ".................####",
  "..#..............####", ".###.............####",
  "#####...........####.", ".######.......######.",
  "..#################..", "...###############...",
  ".....###########.....", ".........###.........",
];

// The bowls have flatter sides than an ellipse, as in a monospaced terminal face.
function bowl(x: number, y: number, w: number, h: number, inset = 0) {
  return Math.pow(Math.abs(x / (w - inset * 4)), 2.45) +
    Math.pow(Math.abs(y / (h - inset * 3.4)), 2.45) <= 1;
}

function ink(letter: string, x: number, y: number) {
  switch (letter) {
    case "K": return x < 4 || (y <= 21 && Math.abs(x - (18.6 - y * .833)) <= 2.3) ||
      (y >= 14 && Math.abs(x - (8 + (y - 14) * .66)) <= 2.2);
    case "I": return true;
    case "D": {
      const dx = Math.max(0, x - 8.5);
      return x < 4 || (bowl(dx, y - 15, 12.4, 15.6) && !bowl(dx, y - 15, 12.4, 15.6, 1));
    }
    case "O": return bowl(x - 11.5, y - 15.5, 12.1, 16.1) &&
      !bowl(x - 11.5, y - 15.5, 12.1, 16.1, 1);
    case "E": return x < 4 || y < 4 || y >= 28 || (x < 18 && y >= 14 && y <= 16);
    case "R": {
      const dx = Math.max(0, x - 10);
      return x < 4 || (bowl(dx, y - 8.5, 10.1, 9.1) && !bowl(dx, y - 8.5, 10.1, 9.1, 1)) ||
        (y >= 16 && Math.abs(x - (10.4 + (y - 16) * .6)) < 2.3);
    }
    case "S": return sShape[y]?.[x] === "#";
    default: return false;
  }
}

const glyphs = ["K", "I", "K", "K", "O", "D", "E", "R", "I", "S", "O"];
const starts = [0, 28, 40, 67, 92, 122, 150, 176, 204, 214, 240];
const widths = [21, 4, 21, 21, 24, 21, 19, 21, 4, 21, 24];

export const wordmark = raster(264, 32, (x, y) => {
  const index = starts.findLastIndex(left => left <= x);
  const letter = glyphs[index]!;
  const offset = x - starts[index]!;
  if (offset >= widths[index]! || (y === 31 && !["S", "O"].includes(letter))) return false;
  return ink(letter, offset, y);
});

type MarkProps = { className?: string };

export function PixelLogo({ className }: MarkProps) {
  return (
    <svg className={className} viewBox={wordmark.viewBox} fill="currentColor"
      role="img" aria-label="kikkoderiso" xmlns="http://www.w3.org/2000/svg">
      <path d={wordmark.path} />
    </svg>
  );
}

export function Mountains({ className }: MarkProps) {
  return (
    <svg className={className} viewBox={peaks.viewBox} fill="currentColor"
      aria-hidden="true" xmlns="http://www.w3.org/2000/svg">
      <path d={peaks.path} />
    </svg>
  );
}
