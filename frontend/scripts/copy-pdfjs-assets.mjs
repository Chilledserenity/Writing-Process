// Copies PDF.js runtime assets (standard fonts, CMaps, wasm decoders) into dist so the viewer
// never needs the network. Run automatically by `npm run build`.
import { cpSync } from "node:fs";
for (const d of ["standard_fonts", "cmaps", "wasm", "iccs"]) {
  cpSync(`node_modules/pdfjs-dist/${d}`, `dist/pdfjs/${d}`, { recursive: true });
}
console.log("pdfjs assets copied");
