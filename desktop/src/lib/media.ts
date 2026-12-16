export type MediaKind = "image" | "video";

/** Some local files have no MIME type on Windows, so fall back to their suffix. */
export function mediaKind(file: Pick<File, "type" | "name" | "size">): MediaKind | null {
  if (!file.size) return null;
  const type = file.type.toLowerCase();
  if (type.startsWith("image/")) return "image";
  if (type.startsWith("video/")) return "video";
  if (type && type !== "application/octet-stream") return null;
  if (/\.(png|jpe?g|gif|webp|bmp|avif|heic|heif|tiff?)$/i.test(file.name)) return "image";
  if (/\.(mp4|m4v|mov|webm|ogv|avi|mkv|wmv)$/i.test(file.name)) return "video";
  return null;
}
