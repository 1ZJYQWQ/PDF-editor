export const FONT_SANS = '"PDFTextSans"';
export const FONT_SERIF = '"PDFTextSerif"';
export const FONT_MONO = '"PDFTextMono"';

export function familyOf(name) {
  const s = String(name || "").toLowerCase();
  if (/mono|courier|consol/.test(s)) return FONT_MONO;
  if (/sans|arial|helvet|verdana|segoe|yahei|heiti/.test(s)) return FONT_SANS;
  if (/serif|times|roman|georgia|cambria|song|ming/.test(s)) return FONT_SERIF;
  return FONT_SANS;
}

export function patchTextStyles(text) {
  if (!text || !text.styles) return text;
  for (const k of Object.keys(text.styles)) {
    const st = text.styles[k];
    if (st && typeof st.fontFamily === "string") {
      st.fontFamily = familyOf(st.fontFamily);
    }
  }
  return text;
}
