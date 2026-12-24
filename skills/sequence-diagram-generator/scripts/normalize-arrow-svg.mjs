#!/usr/bin/env node
/** 修正已安装 whiteboard-cli 0.2.13 的原生 SVG 箭头连接几何；不访问线上。 */
import { readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export function normalizeArrowSvg(svg) {
  svg = svg.replace(/(<marker\b[^>]*\bid="connector-arrow-\d+"[^>]*\brefX=")7("[^>]*>[\s\S]*?<path\b[^>]*\bd="M 0 -6 L 6 0 L 0 6 M 0 0 L 6 0"[^>]*\/>)/g,
    (_, prefix, suffix) => `${prefix}6${suffix}`);
  svg = svg.replace(/(<path\b[^>]*\bmarker-end="url\(#connector-arrow-\d+\)"[^>]*\bstroke-dasharray=")0 0 ([\d.]+) 7(")/g,
    (_, prefix, length, suffix) => `${prefix}0 0 ${Number(length) + 1} 6${suffix}`);
  return svg;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const input = realpathSync(process.argv[1]);
  const output = resolve(process.argv[2] ?? '');
  if (input === output) throw new Error('输出不能覆盖原始 SVG');
  writeFileSync(output, normalizeArrowSvg(readFileSync(input, 'utf8')), 'utf8');
}
