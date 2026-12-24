#!/usr/bin/env node
/** 只放宽 whiteboard-cli 从 Mermaid 转换出的单列表格分组框；不写在线画板。 */
import { existsSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

/** 分组框相对最左/最右生命线外缘各保留的横向边距（px）。 */
export const FRAME_SIDE_INSET = 24;
/** 纵向嵌套的父框比子框每侧额外加宽的阶梯（px），避免嵌套框共用同一条边线。 */
export const FRAME_NEST_INSET = 16;
/** 标题行最小高度（px）；转换器原生 36px 会把标题挤成竖排。 */
export const FRAME_TITLE_ROW_MIN_HEIGHT = 56;
export const FRAME_KINDS = new Set(['alt', 'loop', 'opt']);
const FRAME_NEST_EPSILON = 1e-6;

function invalid(message) {
  throw new Error(message);
}

function finite(value, label, positive = false) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || (positive && value === 0)) {
    invalid(`${label} 必须是非负${positive ? '且大于零的' : '的'}有限数值`);
  }
  return value;
}

function frameKind(node) {
  if (node.type !== 'combined_fragment') return null;
  const table = node.table;
  if (!table || typeof table !== 'object' || !table.meta || !Array.isArray(table.cells)) {
    invalid(`${node.id ?? '分组框'} 缺少原生 table 结构`);
  }
  const title = table.cells.find(cell => cell.col_index === 1 && cell.row_index === 1);
  if (!title || typeof title.text?.text !== 'string') invalid(`${node.id ?? '分组框'} 缺少首行标题`);
  return title.text.text.trim().toLowerCase();
}

/** 同一份 raw 中全部生命线（含 actor_lifeline）的横向范围；不含激活条、消息等其它节点。 */
function lifelineSpan(raw) {
  const lines = raw.nodes.filter(node => node.type === 'life_line');
  if (lines.length === 0) {
    invalid('缺少 life_line 节点，无法计算分组框应覆盖的生命线范围');
  }
  let left = Infinity;
  let right = -Infinity;
  for (const line of lines) {
    const label = typeof line.id === 'string' && line.id ? line.id : 'life_line';
    if (line.parent_id) invalid(`${label} 存在父容器，不能按当前顶层坐标计算生命线范围`);
    const x = finite(line.x, `${label}.x`);
    const width = finite(line.width, `${label}.width`, true);
    left = Math.min(left, x);
    right = Math.max(right, x + width);
  }
  return { left, right };
}

export function widenNativeFrames(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw) || !Array.isArray(raw.nodes)) {
    invalid('输入必须是 whiteboard-cli --to openapi 生成的 JSON 对象，并包含 nodes 数组');
  }
  if (raw.nodes.some(node => !node || typeof node !== 'object')) invalid('nodes 中存在非对象节点');

  const changes = [];
  const seen = new Set();
  for (const node of raw.nodes) {
    const kind = frameKind(node);
    if (!FRAME_KINDS.has(kind)) continue;
    if (typeof node.id !== 'string' || !node.id || seen.has(node.id)) invalid('目标分组框缺少唯一 id');
    seen.add(node.id);
    if (node.parent_id) invalid(`${node.id} 存在父容器，不能按当前顶层坐标调整`);
    const meta = node.table.meta;
    if (meta.col_num !== 1 || !Array.isArray(meta.col_sizes) || meta.col_sizes.length !== 1) {
      invalid(`${node.id} 不是单列表格分组框，不能按已确认的平铺方案调整`);
    }
    if (!Number.isInteger(meta.row_num) || meta.row_num < 1) invalid(`${node.id} 的行数无效`);
    if (!Array.isArray(meta.row_sizes) || meta.row_sizes.length !== meta.row_num) {
      invalid(`${node.id} 的行结构不完整`);
    }
    const rowHeights = meta.row_sizes.map((row, index) =>
      finite(row, `${node.id}.table.meta.row_sizes[${index}]`, true));
    const x = finite(node.x, `${node.id}.x`);
    const y = finite(node.y, `${node.id}.y`);
    const nodeWidth = finite(node.width, `${node.id}.width`);
    const height = finite(node.height, `${node.id}.height`);
    const columnWidth = finite(meta.col_sizes[0], `${node.id}.table.meta.col_sizes[0]`, true);
    // whiteboard-cli 0.2.13 原生输出里 node.width / node.height 都是 0，真实宽高只在表格元信息中。
    // 因此 node.width=0 时以 col_sizes[0] 作为有效宽度；非退化的输出仍要求它与列宽一致。
    if (nodeWidth !== 0 && Math.abs(nodeWidth - columnWidth) > 1e-6) {
      invalid(`${node.id} 的宽度与列宽不一致；请输入本次由 whiteboard-cli 新生成的转换结果`);
    }
    changes.push({
      id: node.id,
      kind,
      x,
      width: columnWidth,
      height,
      columnWidth,
      titleRowHeight: rowHeights[0],
      y,
      bottom: y + rowHeights.reduce((sum, row) => sum + row, 0),
    });
  }

  // whiteboard-cli 0.2.13 把 Mermaid 的嵌套控制框导出成同一原点的顶层单列框，
  // 没有 parent_id。这里只按纵向包含关系恢复父子层级：纵向相交的框必须严格包含，
  // 两个框纵向完全相同或部分相交时无法判定，直接拒绝。
  for (const [index, first] of changes.entries()) {
    for (const second of changes.slice(index + 1)) {
      const overlap = Math.min(first.bottom, second.bottom) - Math.max(first.y, second.y);
      if (overlap <= FRAME_NEST_EPSILON) continue;
      const firstContains = first.y <= second.y + FRAME_NEST_EPSILON
        && first.bottom >= second.bottom - FRAME_NEST_EPSILON;
      const secondContains = second.y <= first.y + FRAME_NEST_EPSILON
        && second.bottom >= first.bottom - FRAME_NEST_EPSILON;
      if (firstContains === secondContains) {
        invalid(`${first.id} 与 ${second.id} 纵向相交但不是严格嵌套，无法确定边框层级`);
      }
    }
  }
  for (const child of changes) {
    const containers = changes.filter(parent => parent !== child
      && parent.y <= child.y + FRAME_NEST_EPSILON
      && parent.bottom >= child.bottom - FRAME_NEST_EPSILON
      && (parent.y < child.y - FRAME_NEST_EPSILON
        || parent.bottom > child.bottom + FRAME_NEST_EPSILON));
    if (containers.length === 0) {
      child.parentId = null;
      continue;
    }
    containers.sort((left, right) => (left.bottom - left.y) - (right.bottom - right.y));
    const parent = containers[0];
    child.parentId = parent.id;
  }
  for (const frame of changes) {
    let depth = 0;
    const seen = new Set([frame.id]);
    for (let parentId = frame.parentId; parentId; ) {
      if (seen.has(parentId)) invalid('分组框的纵向嵌套关系成环');
      seen.add(parentId);
      const parent = changes.find(candidate => candidate.id === parentId);
      if (!parent) invalid(`${frame.id} 的父分组框 ${parentId} 不存在`);
      depth += 1;
      parentId = parent.parentId;
    }
    frame.nestDepth = depth;
  }
  for (const frame of changes) {
    frame.childIds = changes.filter(candidate => candidate.parentId === frame.id).map(child => child.id);
  }

  let bounds = null;
  if (changes.length > 0) {
    const span = lifelineSpan(raw);
    bounds = {
      // 纯 participant 图（无 actor）的最左生命线 x=0；此时左边距贴齐画布原点 0，不产生负坐标。
      left: Math.max(0, span.left - FRAME_SIDE_INSET),
      right: span.right + FRAME_SIDE_INSET,
      lifelineLeft: span.left,
      lifelineRight: span.right,
    };
  }

  const output = structuredClone(raw);
  const byId = new Map(output.nodes.map(node => [node.id, node]));
  // 从最内层开始计算：叶子框取生命线目标范围与原范围的并集；父框除同样范围外，
  // 还必须在每个子框两侧各多出 FRAME_NEST_INSET，因而嵌套层级越多外框越宽。
  // 外层框的 x 可以小于 0（飞书画板节点允许负坐标），不再把外层左边界钳在画布原点，
  // 否则所有层级的左框线仍会重叠在同一条线上。
  const insideOut = [...changes].sort((left, right) =>
    (left.bottom - left.y) - (right.bottom - right.y));
  for (const change of insideOut) {
    const node = byId.get(change.id);
    // 目标范围与原始范围取并集：只扩不缩，且不丢失原框已覆盖的左右边界。
    let afterX = Math.min(change.x, bounds.left);
    let afterRight = Math.max(change.x + change.width, bounds.right);
    for (const child of changes.filter(candidate => candidate.parentId === change.id)) {
      afterX = Math.min(afterX, child.afterX - FRAME_NEST_INSET);
      afterRight = Math.max(afterRight, child.afterRight + FRAME_NEST_INSET);
    }
    const afterWidth = afterRight - afterX;
    const afterTitleRowHeight = Math.max(change.titleRowHeight, FRAME_TITLE_ROW_MIN_HEIGHT);
    node.x = afterX;
    node.width = afterWidth;
    node.table.meta.col_sizes[0] = afterWidth;
    node.table.meta.row_sizes[0] = afterTitleRowHeight;
    // node.height 与 row_sizes[1:] 保持转换器原值：纵向几何由 row_sizes 承载，不改消息等其它节点。
    change.afterX = afterX;
    change.afterRight = afterRight;
    change.afterWidth = afterWidth;
    change.afterTitleRowHeight = afterTitleRowHeight;
  }

  return {
    value: output,
    summary: {
      side_inset_px: FRAME_SIDE_INSET,
      nest_inset_px: FRAME_NEST_INSET,
      title_row_min_height_px: FRAME_TITLE_ROW_MIN_HEIGHT,
      lifeline_left_px: bounds?.lifelineLeft ?? null,
      lifeline_right_px: bounds?.lifelineRight ?? null,
      target_left_px: bounds?.left ?? null,
      target_right_px: bounds?.right ?? null,
      frames: changes.map(change => ({
        id: change.id,
        kind: change.kind,
        x_before: change.x,
        x_after: change.afterX,
        // width_before 是有效宽度：node.width=0 时取 col_sizes[0]，与宽度增量口径一致。
        width_before: change.width,
        width_after: change.afterWidth,
        width_increase_px: change.afterWidth - change.width,
        col_width_before: change.columnWidth,
        col_width_after: change.afterWidth,
        title_row_height_before: change.titleRowHeight,
        title_row_height_after: change.afterTitleRowHeight,
        height_before: change.height,
        height_after: change.height,
        nest_depth: change.nestDepth,
        child_ids: change.childIds,
      })),
    },
  };
}

function samePath(left, right) {
  const normalize = value => resolve(value).replaceAll('\\', '/').toLowerCase();
  return normalize(left) === normalize(right);
}

function main(args) {
  if (args.length !== 2 || args.some(arg => arg.startsWith('-'))) {
    invalid('用法：node widen-frames.mjs <whiteboard-cli 新转换的 raw.json> <新输出文件.json>');
  }
  const input = realpathSync(args[0]);
  const output = resolve(args[1]);
  if (samePath(input, output)) invalid('输出不能覆盖原始转换文件');
  if (existsSync(output)) invalid('输出文件已存在；请选择新路径并保留原始转换文件');
  const raw = JSON.parse(readFileSync(input, 'utf8'));
  const { value, summary } = widenNativeFrames(raw);
  writeFileSync(output, JSON.stringify(value, null, 2) + '\n', { encoding: 'utf8', flag: 'wx' });
  process.stdout.write(JSON.stringify({ input, output, ...summary }) + '\n');
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    main(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`widen-frames: ${error.message}\n`);
    process.exitCode = 1;
  }
}
