export function pickTarget(mode, noSource) {
  if (mode !== 'copy' && mode !== 'inplace') return 'data';
  if (mode === 'inplace' && noSource) return 'copy';
  return mode;
}

export function shouldFlush(mode, docId, filePath) {
  if (mode === 'data') return false;
  if (!docId) return false;
  if (!filePath) return false;
  return true;
}
