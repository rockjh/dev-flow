#!/usr/bin/env node
/**
 * 按业务参与方调整 whiteboard-cli 0.2.13 导出的单列控制框范围；不写在线画板。
 *
 * 与旧的全局生命线扩框不同：每个控制框只覆盖其 Mermaid 控制树中直属消息的
 * sender/receiver 生命线，父框再并入直接子框范围并向每侧至少外扩嵌套边距。
 * 源 Mermaid 是必需的：父子关系来自控制树，原始 raw 的纵向包含仅用于校验。
 */
import { existsSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

/** 分组框相对参与方生命线实际左右边界各保留的横向安全边距（px）。 */
export const FRAME_SIDE_INSET = 24;
/** 纵向嵌套的父框比自身与直接子框并集每侧额外加宽的阶梯（px）。 */
export const FRAME_NEST_INSET = 16;
/** 标题行最小高度（px）；只表示布局下限，不证明文字可读。 */
export const FRAME_TITLE_ROW_MIN_HEIGHT = 56;
export const FRAME_KINDS = new Set(['alt', 'loop', 'opt']);
/** 浮点回读与纵向严格包含比较使用的极小容差。 */
export const FRAME_SCOPE_EPSILON = 1e-6;

const MESSAGE_PATTERN = /^(\w+)\s*(-->>|->>|-->|->|--\)|-\))([+-]?)\s*(\w+)\s*:\s*(.*)$/;
const PARTICIPANT_PATTERN = /^(participant|actor)\s+(\w+)(?:\s+as\s+(.+))?$/;
const CONTROL_PATTERN = /^(alt|opt|loop|par|else|and)\s+(.*)$/;

function invalid(message) {
  throw new Error(message);
}

function finite(value, label, positive = false) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || (positive && value === 0)) {
    invalid(`${label} 必须是非负${positive ? '且大于零的' : '的'}有限数值`);
  }
  return value;
}

function signed(value, label) {
  if (typeof value !== 'number' || !Number.isFinite(value)) invalid(`${label} 必须是有限数值`);
  return value;
}

/** 与既有原生结构规则一致的可见文本比较：只去掉 <br/> 与空白，不改写文字。 */
function clean(value) {
  return String(value ?? '').replace(/<br\s*\/?>/gi, '').replace(/\s+/g, '');
}

/**
 * 解析源 Mermaid 的控制树。只实现本助手支持且既有原生适配器接受的时序语句；
 * par/and、其它控制结构和未知语句都明确失败，不把未知结构当成普通消息。
 */
function parseMermaid(mermaid) {
  if (typeof mermaid !== 'string' || !mermaid.trim()) {
    invalid('缺少源 Mermaid；必须同时提供源 Mermaid 才能区分真实父子框与 alt/else 兄弟分支');
  }
  const lines = mermaid.split(/\r?\n/).map(line => line.trim())
    .filter(line => line && !line.startsWith('%%'));
  if (lines.length === 0 || lines[0] !== 'sequenceDiagram') {
    invalid('源 Mermaid 不是 sequenceDiagram 时序图');
  }
  const participants = new Map();
  const messages = [];
  const frames = [];
  const stack = [];
  for (let offset = 1; offset < lines.length; offset += 1) {
    const line = lines[offset];
    const lineNumber = offset + 1;
    let match = PARTICIPANT_PATTERN.exec(line);
    if (match) {
      const [, kind, alias, label] = match;
      if (participants.has(alias)) invalid(`源 Mermaid 第 ${lineNumber} 行参与者 ${alias} 重复声明`);
      participants.set(alias, { alias, isActor: kind === 'actor', label: clean(label || alias) });
      continue;
    }
    match = MESSAGE_PATTERN.exec(line);
    if (match) {
      const [, senderAlias, , , receiverAlias, caption] = match;
      if (!participants.has(senderAlias) || !participants.has(receiverAlias)) {
        invalid(`源 Mermaid 第 ${lineNumber} 行消息端点不是已声明参与者：${line}`);
      }
      const owner = stack.length ? stack[stack.length - 1] : null;
      const message = { order: messages.length, line: lineNumber, senderAlias, receiverAlias, caption, owner };
      messages.push(message);
      if (owner) owner.directMessages.push(message);
      continue;
    }
    match = CONTROL_PATTERN.exec(line);
    if (match) {
      const [, kind, label] = match;
      if (kind === 'par' || kind === 'and') {
        invalid(`源 Mermaid 第 ${lineNumber} 行使用不支持的控制框 ${kind}；本助手只支持 alt/opt/loop`);
      }
      if (kind === 'else') {
        const top = stack[stack.length - 1];
        if (!top || top.kind !== 'alt') invalid(`源 Mermaid 第 ${lineNumber} 行 else 没有对应的 alt`);
        top.branches.push({ label: clean(label), line: lineNumber });
        continue;
      }
      const parent = stack.length ? stack[stack.length - 1] : null;
      const frame = {
        kind, label: clean(label), line: lineNumber, parent, children: [], directMessages: [],
        branches: [{ label: clean(label), line: lineNumber }], depth: stack.length,
      };
      if (parent) parent.children.push(frame);
      frames.push(frame);
      stack.push(frame);
      continue;
    }
    match = /^(activate|deactivate)\s+(\w+)$/.exec(line);
    if (match) {
      if (!participants.has(match[2])) invalid(`源 Mermaid 第 ${lineNumber} 行激活未知参与者 ${match[2]}`);
      continue;
    }
    if (line === 'end') {
      if (stack.length === 0) invalid(`源 Mermaid 第 ${lineNumber} 行多出 end`);
      stack.pop();
      continue;
    }
    if (line === 'autonumber') continue;
    if (line.startsWith('Note ') || line.startsWith('note ')) continue;
    invalid(`源 Mermaid 第 ${lineNumber} 行不是本助手支持的时序语句：${line}`);
  }
  if (stack.length) invalid('源 Mermaid 控制框没有闭合');
  if (participants.size === 0 || messages.length === 0) invalid('源 Mermaid 缺少参与者或有序消息');
  return { participants, messages, frames };
}

function validateRawShape(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw) || !Array.isArray(raw.nodes)) {
    invalid('输入必须是 whiteboard-cli --to openapi 生成的 JSON 对象，并包含 nodes 数组');
  }
  const byId = new Map();
  for (const [index, node] of raw.nodes.entries()) {
    if (!node || typeof node !== 'object' || Array.isArray(node)) invalid(`nodes[${index}] 不是对象节点`);
    if (typeof node.id !== 'string' || !node.id) invalid(`nodes[${index}] 缺少非空字符串 id`);
    if (byId.has(node.id)) invalid(`原生节点 id 重复：${node.id}`);
    byId.set(node.id, node);
  }
  return byId;
}

/** 读取生命线标签：participant 在节点 text，actor 通常在子 text_shape。 */
function lifelineLabel(node, byId, raw) {
  const own = node.text && typeof node.text === 'object' && typeof node.text.text === 'string' ? node.text.text : '';
  if (own.strip?.() || own.trim()) return own;
  const children = raw.nodes.filter(child => child.parent_id === node.id && child.type === 'text_shape');
  const texts = children.map(child => child.text && typeof child.text === 'object' && typeof child.text.text === 'string'
    ? child.text.text : null).filter(text => text !== null && text.trim() !== '');
  if (texts.length === 1) return texts[0];
  if (texts.length === 0) invalid(`生命线 ${node.id} 缺少可见标签，无法与 Mermaid 参与者绑定`);
  invalid(`生命线 ${node.id} 存在多个文字标签，无法唯一绑定 Mermaid 参与者`);
}

/** 读取原生连接线的绝对起点与终点，并检查端点是否在生命线盒内。 */
function absoluteConnector(node, byId) {
  const connector = node.connector;
  if (!connector || typeof connector !== 'object') invalid(`连线 ${node.id} 缺少 connector`);
  const start = connector.start && connector.start.position;
  const end = connector.end && connector.end.position;
  if (!start || typeof start !== 'object' || !end || typeof end !== 'object') {
    invalid(`连线 ${node.id} 缺少可测量的起止坐标`);
  }
  let ox = 0;
  let oy = 0;
  if (node.parent_id) {
    const parent = byId.get(node.parent_id);
    if (!parent || parent.type !== 'life_line') {
      invalid(`连线 ${node.id} 的父容器不是原始转换的生命线，不能绑定端点参与方`);
    }
    ox = parent.x;
    oy = parent.y;
  }
  return {
    sx: ox + signed(start.x, `${node.id}.connector.start.position.x`),
    sy: oy + signed(start.y, `${node.id}.connector.start.position.y`),
    ex: ox + signed(end.x, `${node.id}.connector.end.position.x`),
    ey: oy + signed(end.y, `${node.id}.connector.end.position.y`),
  };
}

function pointActor(actors, x, y) {
  return actors.filter(actor => actor.x - FRAME_SCOPE_EPSILON <= x
    && x <= actor.x + actor.width + FRAME_SCOPE_EPSILON
    && actor.y - FRAME_SCOPE_EPSILON <= y
    && y <= actor.bottom + FRAME_SCOPE_EPSILON);
}

/** 读取并校验 raw 中的生命线、消息与单列控制框，和 Mermaid 逐项绑定。 */
function readNative(raw, source) {
  const byId = validateRawShape(raw);
  const participants = [...source.participants.values()];
  const actorEntries = raw.nodes.filter(node => node.type === 'life_line');
  const actors = [];
  for (const node of actorEntries) {
    if (node.parent_id) invalid(`生命线 ${node.id} 存在父容器，不能按当前顶层坐标计算生命线范围`);
    const x = finite(node.x, `${node.id}.x`);
    const y = finite(node.y, `${node.id}.y`);
    const width = finite(node.width, `${node.id}.width`, true);
    const height = finite(node.height, `${node.id}.height`);
    if (!node.lifeline || typeof node.lifeline !== 'object') invalid(`生命线 ${node.id} 缺少 lifeline 几何`);
    const size = finite(node.lifeline.size, `${node.id}.lifeline.size`);
    const type = node.lifeline.type;
    if (type !== 'actor_lifeline' && type !== 'round_rect') {
      invalid(`生命线 ${node.id} 的类型 ${String(type)} 不受支持`);
    }
    const label = clean(lifelineLabel(node, byId, raw));
    if (!label) invalid(`生命线 ${node.id} 标签为空`);
    actors.push({ id: node.id, label, alias: null, isActor: type === 'actor_lifeline', x, y, width, height, size,
      right: x + width, bottom: y + height + size });
  }
  if (actors.length === 0) invalid('缺少 life_line 节点，无法绑定参与方生命线');
  const byLabel = new Map();
  for (const actor of actors) {
    if (byLabel.has(actor.label)) invalid(`原生生命线标签重复，无法唯一绑定 Mermaid 参与者：${actor.label}`);
    byLabel.set(actor.label, actor);
  }
  const aliasToActor = new Map();
  for (const participant of participants) {
    const actor = byLabel.get(participant.label);
    if (!actor) invalid(`Mermaid 参与者 ${participant.alias}（${participant.label}）找不到对应的原生 life_line`);
    if (actor.isActor !== participant.isActor) {
      invalid(`参与者 ${participant.alias} 的角色与原生生命线 ${actor.id} 的类型不一致`);
    }
    actor.alias = participant.alias;
    aliasToActor.set(participant.alias, actor);
  }
  if (participants.length !== actors.length) {
    const matched = new Set([...aliasToActor.values()].map(actor => actor.id));
    invalid(`原生生命线与 Mermaid 参与者数量不一致，未绑定生命线：${actors.filter(a => !matched.has(a.id)).map(a => a.id).join('、')}`);
  }

  const rawMessages = [];
  for (const node of raw.nodes) {
    if (node.type !== 'connector') continue;
    const { sx, sy, ex, ey } = absoluteConnector(node, byId);
    const starts = pointActor(actors, sx, sy);
    const ends = pointActor(actors, ex, ey);
    if (starts.length !== 1) invalid(`连线 ${node.id} 的起点不在唯一生命线上，无法绑定发送参与方`);
    if (ends.length !== 1) invalid(`连线 ${node.id} 的终点不在唯一生命线上，无法绑定接收参与方`);
    const sender = starts[0];
    const receiver = ends[0];
    const vertical = Math.abs(sy - ey) > FRAME_SCOPE_EPSILON;
    if (vertical && Math.abs(sx - ex) > FRAME_SCOPE_EPSILON) invalid(`连线 ${node.id} 不是水平或垂直时序消息`);
    if (vertical !== (sender.id === receiver.id)) invalid(`连线 ${node.id} 的方向不符合自调用或跨参与者消息`);
    const captions = node.connector.captions && node.connector.captions.data;
    if (!Array.isArray(captions) || captions.some(item => !item || typeof item !== 'object' || typeof item.text !== 'string')) {
      invalid(`连线 ${node.id} 的 captions 结构无效，无法与 Mermaid 消息绑定`);
    }
    rawMessages.push({
      id: node.id, index: rawMessages.length, sender, receiver, sy, ey,
      caption: clean(captions.map(item => item.text).join('\n')), y: (sy + ey) / 2,
    });
  }
  rawMessages.sort((left, right) => left.y - right.y || left.index - right.index);
  for (let index = 1; index < rawMessages.length; index += 1) {
    if (Math.abs(rawMessages[index].y - rawMessages[index - 1].y) <= FRAME_SCOPE_EPSILON) {
      invalid(`消息 ${rawMessages[index - 1].id} 与 ${rawMessages[index].id} 纵向同高，无法唯一绑定 Mermaid 消息顺序`);
    }
  }
  if (rawMessages.length !== source.messages.length) {
    invalid(`原生消息数 ${rawMessages.length} 与源 Mermaid 消息数 ${source.messages.length} 不一致，不能绑定控制框参与方`);
  }
  for (let index = 0; index < rawMessages.length; index += 1) {
    const actual = rawMessages[index];
    const wanted = source.messages[index];
    const sender = aliasToActor.get(wanted.senderAlias);
    const receiver = aliasToActor.get(wanted.receiverAlias);
    if (actual.sender.id !== sender.id || actual.receiver.id !== receiver.id) {
      invalid(`第 ${index + 1} 条消息 ${actual.id} 的起止参与方与源 Mermaid 第 ${wanted.line} 行不一致`);
    }
    if (actual.caption !== clean(wanted.caption)) {
      invalid(`第 ${index + 1} 条消息 ${actual.id} 的文案与源 Mermaid 第 ${wanted.line} 行不一致`);
    }
    actual.senderAlias = wanted.senderAlias;
    actual.receiverAlias = wanted.receiverAlias;
    wanted.rawMessageId = actual.id;
  }

  const rawFrames = [];
  for (const node of raw.nodes) {
    if (node.type !== 'combined_fragment') continue;
    if (node.parent_id) invalid(`${node.id} 存在父容器，不能按当前顶层坐标调整`);
    const table = node.table;
    if (!table || typeof table !== 'object' || !table.meta || !Array.isArray(table.cells)) {
      invalid(`${node.id} 缺少原生 table 结构`);
    }
    const meta = table.meta;
    if (meta.col_num !== 1 || !Array.isArray(meta.col_sizes) || meta.col_sizes.length !== 1) {
      invalid(`${node.id} 不是单列表格分组框，不能按已确认的平铺方案调整`);
    }
    if (!Number.isInteger(meta.row_num) || meta.row_num < 1) invalid(`${node.id} 的行数无效`);
    if (!Array.isArray(meta.row_sizes) || meta.row_sizes.length !== meta.row_num) {
      invalid(`${node.id} 的行结构不完整`);
    }
    const rowHeights = meta.row_sizes.map((row, index) =>
      finite(row, `${node.id}.table.meta.row_sizes[${index}]`, true));
    // 原始转换器的框 x 可以为负（例如空框或宽框），必须保留并只做有限性校验；
    // 新计算出的首层左界仍由业务范围 max(0, ...) 约定控制，外层父框可继续为负。
    const x = signed(node.x, `${node.id}.x`);
    const y = finite(node.y, `${node.id}.y`);
    const nodeWidth = finite(node.width, `${node.id}.width`);
    const height = finite(node.height, `${node.id}.height`);
    const columnWidth = finite(meta.col_sizes[0], `${node.id}.table.meta.col_sizes[0]`, true);
    // whiteboard-cli 0.2.13 的 node.width / node.height 可以为 0；有效宽度是唯一列宽。
    if (nodeWidth !== 0 && Math.abs(nodeWidth - columnWidth) > FRAME_SCOPE_EPSILON) {
      invalid(`${node.id} 的宽度与列宽不一致；请输入本次由 whiteboard-cli 新生成的转换结果`);
    }
    const titleCell = table.cells.find(cell => cell && cell.row_index === 1 && cell.col_index === 1);
    if (!titleCell || !titleCell.text || typeof titleCell.text.text !== 'string') {
      invalid(`${node.id} 缺少首行标题`);
    }
    const kind = titleCell.text.text.trim().toLowerCase();
    if (!FRAME_KINDS.has(kind)) invalid(`控制框 ${node.id} 的类型 ${kind || '空'} 不受支持；只支持 alt/opt/loop`);
    const branches = [];
    for (let row = 2; row <= meta.row_num; row += 1) {
      const cells = table.cells.filter(cell => cell && cell.row_index === row && cell.col_index === 1);
      if (cells.length !== 1 || !cells[0].text || typeof cells[0].text.text !== 'string') {
        invalid(`${node.id} 缺少第 ${row} 行分支标题，与控制树不一致`);
      }
      let label = cells[0].text.text.trim();
      if (label.startsWith('[') && label.endsWith(']')) label = label.slice(1, -1);
      branches.push(clean(label));
    }
    rawFrames.push({ id: node.id, kind, branches, x, y, width: columnWidth, nodeWidth, height,
      titleRowHeight: rowHeights[0], rowHeights, bottom: y + rowHeights.reduce((sum, row) => sum + row, 0),
      index: rawFrames.length });
  }
  if (rawFrames.length !== source.frames.length) {
    invalid(`原生控制框数 ${rawFrames.length} 与源 Mermaid 控制框数 ${source.frames.length} 不一致`);
  }

  // 先按 y/底边排序把 raw 与 Mermaid 先序控制树对齐；这一步只是候选映射，
  // 随后用源控制树严格校验父子关系，绝不把纵向包含当作父子事实来源。
  const verticalOrder = [...rawFrames].sort((left, right) => left.y - right.y
    || right.bottom - left.bottom || left.x - right.x || left.id.localeCompare(right.id));
  for (let index = 0; index < source.frames.length; index += 1) {
    const tree = source.frames[index];
    const rawFrame = verticalOrder[index];
    if (rawFrame.kind !== tree.kind) {
      invalid(`控制框结构与源 Mermaid 不一致：Mermaid 第 ${tree.line} 行是 ${tree.kind}（${tree.label}），`
        + `对应纵向位置 ${rawFrame.id} 是 ${rawFrame.kind}`);
    }
    const sameBranches = rawFrame.branches.length === tree.branches.length
      && rawFrame.branches.every((label, branchIndex) => label === tree.branches[branchIndex].label);
    if (!sameBranches) {
      invalid(`控制框 ${rawFrame.id} 的分支与源 Mermaid 第 ${tree.line} 行 ${tree.kind} 不一致：`
        + `原生 ${JSON.stringify(rawFrame.branches)}，源 ${JSON.stringify(tree.branches.map(branch => branch.label))}`);
    }
    rawFrame.tree = tree;
    tree.raw = rawFrame;
  }

  for (const [index, first] of rawFrames.entries()) {
    for (const second of rawFrames.slice(index + 1)) {
      const overlap = Math.min(first.bottom, second.bottom) - Math.max(first.y, second.y);
      if (overlap <= FRAME_SCOPE_EPSILON) continue;
      const firstContains = first.y <= second.y + FRAME_SCOPE_EPSILON
        && first.bottom >= second.bottom - FRAME_SCOPE_EPSILON;
      const secondContains = second.y <= first.y + FRAME_SCOPE_EPSILON
        && second.bottom >= first.bottom - FRAME_SCOPE_EPSILON;
      if (firstContains === secondContains) {
        invalid(`${first.id} 与 ${second.id} 纵向相交但不是严格嵌套（同高或部分相交），无法确定边框层级`);
      }
    }
  }
  for (const rawFrame of rawFrames) {
    const containers = rawFrames.filter(parent => parent !== rawFrame
      && parent.y <= rawFrame.y + FRAME_SCOPE_EPSILON
      && parent.bottom >= rawFrame.bottom - FRAME_SCOPE_EPSILON
      && (parent.y < rawFrame.y - FRAME_SCOPE_EPSILON || parent.bottom > rawFrame.bottom + FRAME_SCOPE_EPSILON));
    let nativeParent = null;
    if (containers.length) {
      containers.sort((left, right) => (left.bottom - left.y) - (right.bottom - right.y)
        || left.id.localeCompare(right.id));
      nativeParent = containers[0];
    }
    const treeParent = rawFrame.tree.parent;
    const expectedParent = treeParent ? treeParent.raw : null;
    if ((nativeParent?.id ?? null) !== (expectedParent?.id ?? null)) {
      invalid(`控制框 ${rawFrame.id} 的原生纵向嵌套与源 Mermaid 的真实父子关系不一致：`
        + `纵向父框 ${nativeParent?.id ?? '无'}，源父子框 ${expectedParent?.id ?? '无'}`);
    }
  }
  for (const rawFrame of rawFrames) {
    rawFrame.nestDepth = rawFrame.tree.depth;
  }
  return { actors, aliasToActor, rawMessages, rawFrames };
}

function aliasesOf(messages) {
  const seen = new Set();
  const result = [];
  for (const message of messages) {
    for (const alias of [message.senderAlias, message.receiverAlias]) {
      if (!seen.has(alias)) {
        seen.add(alias);
        result.push(alias);
      }
    }
  }
  return result;
}

function subtreeMessages(source, frame) {
  return source.messages.filter(message => {
    for (let owner = message.owner; owner; owner = owner.parent) {
      if (owner === frame) return true;
    }
    return false;
  });
}

function computeFrameRanges(source, native) {
  for (const tree of source.frames) {
    const rawFrame = tree.raw;
    const directAliases = aliasesOf(tree.directMessages);
    const cumulativeAliases = aliasesOf(subtreeMessages(source, tree));
    tree.directAliases = directAliases;
    tree.frameAliases = cumulativeAliases;
    tree.directMessageIds = tree.directMessages.map(message => message.rawMessageId);
    tree.frameParticipantIds = cumulativeAliases.map(alias => native.aliasToActor.get(alias).id);
    tree.directParticipantIds = directAliases.map(alias => native.aliasToActor.get(alias).id);
    tree.rangeSource = tree.directMessages.length && tree.children.length ? 'messages+children'
      : tree.directMessages.length ? 'messages' : 'children';
    if (tree.directMessages.length === 0 && tree.children.length === 0) {
      invalid(`控制框 ${rawFrame.id}（${tree.kind}，Mermaid 第 ${tree.line} 行 ${tree.label}）`
        + '没有可证实的直接消息或直接子框，无法确定业务范围；不得用全图生命线掩盖空框');
    }
    if (cumulativeAliases.some(alias => !native.aliasToActor.has(alias))) {
      invalid(`控制框 ${rawFrame.id} 的参与方 ${tree.label} 无法绑定原生生命线`);
    }
  }
  function compute(tree) {
    for (const child of tree.children) compute(child);
    let left = Infinity;
    let right = -Infinity;
    if (tree.directAliases.length) {
      const actors = tree.directAliases.map(alias => native.aliasToActor.get(alias));
      const minimum = Math.min(...actors.map(actor => actor.x));
      const maximum = Math.max(...actors.map(actor => actor.x + actor.width));
      left = Math.max(0, minimum - FRAME_SIDE_INSET);
      right = maximum + FRAME_SIDE_INSET;
    }
    for (const child of tree.children) {
      left = Math.min(left, child.afterLeft);
      right = Math.max(right, child.afterRight);
    }
    if (tree.children.length) {
      left -= FRAME_NEST_INSET;
      right += FRAME_NEST_INSET;
    }
    if (!Number.isFinite(left) || !Number.isFinite(right) || right <= left) {
      invalid(`控制框 ${tree.raw.id} 没有可计算的有效横向范围`);
    }
    tree.afterLeft = left;
    tree.afterRight = right;
    tree.afterWidth = right - left;
  }
  for (const tree of source.frames) {
    if (!tree.parent) compute(tree);
  }
}

export function widenNativeFrames(raw, mermaid) {
  const source = parseMermaid(mermaid);
  const native = readNative(raw, source);
  computeFrameRanges(source, native);

  // 已经是本脚本的完成稿时拒绝再次扩框（有效宽度、x 与标题行同时匹配目标）。
  const alreadyWidened = native.rawFrames.length > 0 && native.rawFrames.every(rawFrame =>
    Math.abs(rawFrame.x - rawFrame.tree.afterLeft) <= FRAME_SCOPE_EPSILON
    && Math.abs(rawFrame.width - rawFrame.tree.afterWidth) <= FRAME_SCOPE_EPSILON
    && rawFrame.titleRowHeight >= FRAME_TITLE_ROW_MIN_HEIGHT - FRAME_SCOPE_EPSILON);
  if (alreadyWidened) {
    invalid('输入已经是按业务范围扩框后的结果；请从 whiteboard-cli 新转换的 raw 重新开始，保留原稿并使用新的输出路径');
  }

  const output = structuredClone(raw);
  const byId = new Map(output.nodes.map(node => [node.id, node]));
  for (const rawFrame of native.rawFrames) {
    const tree = rawFrame.tree;
    const node = byId.get(rawFrame.id);
    node.x = tree.afterLeft;
    node.width = tree.afterWidth;
    node.table.meta.col_sizes[0] = tree.afterWidth;
    node.table.meta.row_sizes[0] = Math.max(rawFrame.titleRowHeight, FRAME_TITLE_ROW_MIN_HEIGHT);
    // 其余行、cells、样式、y、node.height 以及其它节点一律保持原转换器输出。
  }

  let bounds = null;
  if (native.rawFrames.length > 0) {
    const actors = native.actors;
    const lifelineLeft = Math.min(...actors.map(actor => actor.x));
    const lifelineRight = Math.max(...actors.map(actor => actor.x + actor.width));
    bounds = {
      // 以下全局跨度只用于诊断，绝不参与任何控制框宽度计算。
      lifelineLeft,
      lifelineRight,
      left: Math.max(0, lifelineLeft - FRAME_SIDE_INSET),
      right: lifelineRight + FRAME_SIDE_INSET,
    };
  }

  return {
    value: output,
    summary: {
      side_inset_px: FRAME_SIDE_INSET,
      nest_inset_px: FRAME_NEST_INSET,
      title_row_min_height_px: FRAME_TITLE_ROW_MIN_HEIGHT,
      // 保留与旧摘要同名的全局字段仅作诊断；frame_scope 计算从未读取它们。
      lifeline_left_px: bounds?.lifelineLeft ?? null,
      lifeline_right_px: bounds?.lifelineRight ?? null,
      target_left_px: bounds?.left ?? null,
      target_right_px: bounds?.right ?? null,
      frames: native.rawFrames.map(rawFrame => {
        const tree = rawFrame.tree;
        const titleAfter = Math.max(rawFrame.titleRowHeight, FRAME_TITLE_ROW_MIN_HEIGHT);
        return {
          id: rawFrame.id,
          kind: tree.kind,
          x_before: rawFrame.x,
          x_after: tree.afterLeft,
          // width_before 是有效宽度：node.width=0 时取 col_sizes[0]。
          width_before: rawFrame.width,
          width_after: tree.afterWidth,
          width_increase_px: tree.afterWidth - rawFrame.width,
          col_width_before: rawFrame.width,
          col_width_after: tree.afterWidth,
          title_row_height_before: rawFrame.titleRowHeight,
          title_row_height_after: titleAfter,
          height_before: rawFrame.height,
          height_after: rawFrame.height,
          nest_depth: rawFrame.nestDepth,
          child_ids: tree.children.map(child => child.raw.id),
          frame_participant_ids: tree.frameParticipantIds,
          frame_participant_aliases: tree.frameAliases,
          direct_participant_ids: tree.directParticipantIds,
          direct_message_ids: tree.directMessageIds,
          range_source: tree.rangeSource,
        };
      }),
    },
  };
}

function samePath(left, right) {
  const normalize = value => resolve(value).replaceAll('\\', '/').toLowerCase();
  return normalize(left) === normalize(right);
}

function main(args) {
  if (args.length !== 3 || args.some(arg => arg.startsWith('-'))) {
    invalid('用法：node widen-frames.mjs <source.mmd> <raw.json> <new-output.json>（不接受旧的 2 参数调用）');
  }
  const mermaidInput = realpathSync(args[0]);
  const rawInput = realpathSync(args[1]);
  const output = resolve(args[2]);
  if (samePath(mermaidInput, rawInput)) invalid('源 Mermaid 与 raw 输入不能是同一个文件');
  if (samePath(rawInput, output) || samePath(mermaidInput, output)) invalid('输出不能覆盖源 Mermaid 或原始 raw 文件');
  if (existsSync(output)) invalid('输出文件已存在；请选择新路径并保留原始转换文件与归一化草稿');
  const mermaid = readFileSync(mermaidInput, 'utf8');
  const raw = JSON.parse(readFileSync(rawInput, 'utf8'));
  const { value, summary } = widenNativeFrames(raw, mermaid);
  writeFileSync(output, JSON.stringify(value, null, 2) + '\n', { encoding: 'utf8', flag: 'wx' });
  process.stdout.write(JSON.stringify({ input: rawInput, mermaid: mermaidInput, output, ...summary }) + '\n');
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    main(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`widen-frames: ${error.message}\n`);
    process.exitCode = 1;
  }
}
