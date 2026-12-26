#!/usr/bin/env node
/** 修正已安装 whiteboard-cli 0.2.13 的原生 SVG 箭头连接几何；不访问线上。 */
import { existsSync, readFileSync, realpathSync, statSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export function normalizeArrowSvg(svg) {
  svg = svg.replace(/(<marker\b[^>]*\bid="connector-arrow-\d+"[^>]*\brefX=")7("[^>]*>[\s\S]*?<path\b[^>]*\bd="M 0 -6 L 6 0 L 0 6 M 0 0 L 6 0"[^>]*\/>)/g,
    (_, prefix, suffix) => `${prefix}6${suffix}`);
  svg = svg.replace(/(<path\b[^>]*\bmarker-end="url\(#connector-arrow-\d+\)"[^>]*\bstroke-dasharray=")0 0 ([\d.]+) 7(")/g,
    (_, prefix, length, suffix) => `${prefix}0 0 ${Number(length) + 1} 6${suffix}`);
  return svg;
}

function samePath(left, right) {
  const normalize = value => {
    const resolved = resolve(value);
    return process.platform === 'win32' ? resolved.toLowerCase() : resolved;
  };
  if (normalize(left) === normalize(right)) return true;
  // 输出尚不存在时不调用 realpath；已存在时再识别指向输入的链接或硬链接。
  if (!existsSync(right)) return false;
  if (normalize(realpathSync(left)) === normalize(realpathSync(right))) return true;
  const input = statSync(left);
  const output = statSync(right);
  return input.dev === output.dev && input.ino === output.ino;
}

function main(args) {
  if (args.length !== 2 || args.some(arg => !arg || arg.startsWith('-'))) {
    throw new Error('用法：node normalize-arrow-svg.mjs <input.svg> <output.svg>');
  }
  const [inputArg, outputArg] = args;
  if (!existsSync(inputArg)) throw new Error(`输入 SVG 不存在：${inputArg}`);
  const input = realpathSync(inputArg);
  if (!statSync(input).isFile()) throw new Error(`输入不是 SVG 文件：${inputArg}`);
  const output = resolve(outputArg);
  if (samePath(input, output)) {
    throw new Error('输出不能与输入为同一路径；请选择另一个输出文件，不得覆盖原始 SVG');
  }
  writeFileSync(output, normalizeArrowSvg(readFileSync(input, 'utf8')), 'utf8');
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    main(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`normalize-arrow-svg: ${error.message}\n`);
    process.exitCode = 1;
  }
}
