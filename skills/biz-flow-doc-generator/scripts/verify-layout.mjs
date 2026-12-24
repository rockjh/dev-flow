// Generated from the sequence-diagram-generator Skill by scripts/sync_sequence_conventions.py; do not edit.

/** 用 Mermaid 自带的浏览器测量真实文字边界；只读输入，产物写入显式指定目录。 */
import fs from 'node:fs';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { createServer } from 'node:net';
import { createRequire } from 'node:module';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';

const sha = data => createHash('sha256').update(data).digest('hex');
const [first, second, output] = process.argv.slice(2);
const probing = first === '--probe';
const renderer = probing ? second : first;
const input = probing ? null : second;
const inspectorHash = sha(fs.readFileSync(fileURLToPath(import.meta.url)));
if (!renderer || (!probing && (!input || !output))) {
  throw new Error('Usage: node verify-layout.mjs <mmdc-path> <Markdown-or-diagrams-JSON> <state-output-directory>');
}
const launcher = fs.realpathSync(renderer);
const requireFromCli = createRequire(launcher);
let moduleFile;
try {
  moduleFile = requireFromCli.resolve('@mermaid-js/mermaid-cli');
} catch (error) {
  // npm 的 Unix 符号链接解析到包内入口，自己的包名可用 exports 解析。
  throw new Error('Cannot resolve the installed @mermaid-js/mermaid-cli package', { cause: error });
}
let packageRoot = path.dirname(moduleFile);
while (!fs.existsSync(path.join(packageRoot, 'package.json'))) {
  const parent = path.dirname(packageRoot);
  if (parent === packageRoot) throw new Error('Cannot locate installed Mermaid CLI package');
  packageRoot = parent;
}
const manifestPath = path.join(packageRoot, 'package.json');
const manifestBytes = fs.readFileSync(manifestPath);
const pkg = JSON.parse(manifestBytes);
if (pkg.name !== '@mermaid-js/mermaid-cli' || typeof pkg.bin?.mmdc !== 'string') {
  throw new Error('Invalid installed Mermaid CLI package');
}
const entry = fs.realpathSync(path.resolve(packageRoot, pkg.bin.mmdc));
const relativeEntry = path.relative(fs.realpathSync(packageRoot), entry);
if (path.isAbsolute(relativeEntry) || relativeEntry.startsWith('..') || !fs.statSync(entry).isFile()
    || (/\.[cm]?js$/i.test(launcher) ? launcher !== entry : !/^mmdc(?:\.cmd|\.exe)?$/i.test(path.basename(launcher)))) {
  throw new Error('Invalid Mermaid renderer entry. Select the installed mmdc or its declared Node entry');
}
const localRequire = createRequire(moduleFile);
const puppeteerFile = localRequire.resolve('puppeteer');
const { default: puppeteer } = await import(pathToFileURL(puppeteerFile));
const browserPath = fs.realpathSync(await puppeteer.executablePath());
const dependencies = Object.fromEntries([moduleFile, entry, puppeteerFile, localRequire.resolve('mermaid'), browserPath]
  .map(file => {
    const stat = fs.statSync(file, { bigint: true });
    return [file, [String(stat.size), String(stat.mtimeNs)]];
  }));
const fontRoots = process.platform === 'win32'
  ? [path.join(process.env.SystemRoot || 'C:/Windows', 'Fonts'),
    ...(process.env.LOCALAPPDATA ? [path.join(process.env.LOCALAPPDATA, 'Microsoft/Windows/Fonts')] : [])]
  : ['/etc/fonts', '/usr/share/fonts', '/usr/local/share/fonts',
    ...(process.env.HOME ? [path.join(process.env.HOME, '.fonts'), path.join(process.env.HOME, '.local/share/fonts'),
      path.join(process.env.HOME, 'Library/Fonts')] : []),
    ...(process.env.XDG_DATA_HOME ? [path.join(process.env.XDG_DATA_HOME, 'fonts')] : [])];
function fontStats(directory) {
  try {
    return fs.readdirSync(directory, { recursive: true, withFileTypes: true })
      .filter(entry => entry.isFile() || entry.isSymbolicLink())
      .map(entry => {
        const file = path.join(entry.parentPath ?? entry.path, entry.name);
        const stat = fs.statSync(file, { bigint: true });
        return [file, String(stat.size), String(stat.mtimeNs)];
      }).sort((a, b) => a[0].localeCompare(b[0], 'en'));
  } catch (error) {
    if (error.code === 'ENOENT' && !fs.existsSync(directory)) return [];
    throw error;
  }
}
const fingerprint = sha(JSON.stringify({ inspectorHash, package: sha(manifestBytes),
  node: process.version, nodePath: process.execPath, platform: process.platform, dependencies,
  fonts: fontRoots.flatMap(fontStats), locale: Intl.DateTimeFormat().resolvedOptions().locale }));
if (probing) {
  process.stdout.write(JSON.stringify({ fingerprint, inspector_sha256: inspectorHash, mermaid_version: pkg.version }));
  process.exit(0);
}
const content = fs.readFileSync(input, 'utf8');
const diagrams = path.extname(input).toLowerCase() === '.md'
  ? [...content.matchAll(/```mermaid\s*\r?\n([\s\S]*?)```/g)].map((m, id) => ({ id, diagram: m[1] }))
  : JSON.parse(content);
if (!Array.isArray(diagrams) || !diagrams.length || diagrams.some(row => !row ||
    !['number', 'string'].includes(typeof row.id) || typeof row.diagram !== 'string' || !row.diagram.trim())
    || new Set(diagrams.map(row => row.id)).size !== diagrams.length) throw new Error('Invalid diagram batch');
fs.mkdirSync(output, { recursive: true });
// 本进程已在启动浏览器前完成同一份环境统计。把环境证据随批落盘，调用方不必
// 为了一次 inspect_layout 再启动一个 Node 进程重复计算相同指纹。
fs.writeFileSync(path.join(output, 'environment.json'), JSON.stringify(
  { fingerprint, inspector_sha256: inspectorHash, mermaid_version: pkg.version }));
const timeout = Number(process.env.DEVFLOW_MERMAID_TIMEOUT || 120) * 1000;
if (!Number.isFinite(timeout) || timeout <= 0) throw new Error('Invalid DEVFLOW_MERMAID_TIMEOUT');
// 本批浏览器经拒绝代理访问外部地址，包含显式 IP 和回环地址。
const proxy = createServer(socket => socket.destroy());
await new Promise((resolve, reject) => {
  proxy.once('error', reject);
  proxy.listen(0, '127.0.0.1', resolve);
});
const browserOptions = { headless: true, pipe: true, timeout, args: ['--disable-background-networking',
  '--disable-quic', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
  '--host-resolver-rules=MAP * ~NOTFOUND', '--proxy-bypass-list=<-loopback>',
  `--proxy-server=127.0.0.1:${proxy.address().port}`] };
const configPath = path.join(output, 'render-config.json');
const browserCloseTimeout = 45000;
function running(handle) {
  return Boolean(handle?.pid && handle.exitCode === null && handle.signalCode === null);
}
function terminateTree(handle) {
  if (!running(handle)) return;
  if (process.platform === 'win32') {
    const killer = path.join(process.env.SystemRoot || 'C:/Windows', 'System32/taskkill.exe');
    spawnSync(killer, ['/PID', String(handle.pid), '/T', '/F'], { windowsHide: true, timeout: 5000 });
  }
  handle.kill('SIGTERM');
}
function cleanBrowserProfile(profile) {
  if (process.platform !== 'win32' || !profile) return;
  // Chromium 的 utility 子进程可能在父进程退出后仍存活，按本次独占 profile 找回。
  const powershell = path.join(process.env.SystemRoot || 'C:/Windows', 'System32/WindowsPowerShell/v1.0/powershell.exe');
  const command = `
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$needle = '(?i)(?:^|\\s)--user-data-dir=(?:"' + [regex]::Escape($env:DEVFLOW_OWNED_BROWSER_PROFILE) + '"|' + [regex]::Escape($env:DEVFLOW_OWNED_BROWSER_PROFILE) + ')(?=\\s|$)'
function Get-OwnedBrowser {
  Get-CimInstance Win32_Process -Filter "Name='$env:DEVFLOW_OWNED_BROWSER_EXE'" | Where-Object {
    $process = Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue
    $_.CommandLine -match $needle -and $process -and -not $process.HasExited
  }
}
# 浏览器退出时，utility 进程可能刚脱离父进程。给文件句柄释放留出时间，仍只处理本批独占目录。
$deadline = [DateTime]::UtcNow.AddSeconds(25)
while ([DateTime]::UtcNow -lt $deadline) {
  $owned = @(Get-OwnedBrowser)
  if (-not $owned) { exit 0 }
  $stopped = @(foreach ($child in $owned) {
    $current = Get-CimInstance Win32_Process -Filter "ProcessId=$($child.ProcessId)"
    if ($current.CreationDate -eq $child.CreationDate -and $current.CommandLine -match $needle) {
      Stop-Process -Id $child.ProcessId -Force -PassThru -ErrorAction SilentlyContinue
    }
  })
  if ($stopped) { $stopped | Wait-Process -Timeout 2 -ErrorAction SilentlyContinue }
  Start-Sleep -Milliseconds 250
}
$remaining = @(Get-OwnedBrowser)
if ($remaining) { Write-Output ('Owned Chromium still running: ' + ($remaining.ProcessId -join ',')); exit 1 }
`;
  const stopped = spawnSync(powershell, ['-NoProfile', '-NonInteractive', '-EncodedCommand', Buffer.from(command, 'utf16le').toString('base64')], {
    windowsHide: true, timeout: 45000, encoding: 'utf8', env: { ...process.env,
      DEVFLOW_OWNED_BROWSER_PROFILE: profile, DEVFLOW_OWNED_BROWSER_EXE: path.basename(browserPath) },
  });
  if (stopped.status !== 0 || stopped.error) {
    throw new Error(`MERMAID_CLEANUP_FAILED: ${stopped.error || stopped.stdout || stopped.stderr || stopped.status}`);
  }
}
function syntaxDiagnostic(detail) {
  const line = /\bParse error on line (\d+)/i.exec(detail)?.[1];
  if (line) return `Mermaid syntax error on line ${line}`;
  if (/UnknownDiagramError|No diagram type detected/i.test(detail)) return 'Mermaid diagram type not recognized';
  return /Parse error/i.test(detail) ? 'Mermaid syntax error' : null;
}
function renderCli(source, destination) {
  return new Promise(resolve => {
    const profile = fs.mkdtempSync(path.join(output, 'chromium-cli-'));
    fs.writeFileSync(configPath, JSON.stringify({ ...browserOptions, userDataDir: profile }));
    const processHandle = spawn(process.execPath, [entry, '-i', source, '-o', destination, '-q', '-p', configPath], {
      shell: false, windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'],
    });
    let stderr = '';
    let timedOut = false;
    processHandle.stderr.setEncoding('utf8');
    processHandle.stderr.on('data', data => { stderr = (stderr + data).slice(-6400); });
    const deadline = setTimeout(() => {
      timedOut = true;
      terminateTree(processHandle);
    }, timeout);
    processHandle.once('error', error => {
      clearTimeout(deadline);
      resolve({ detail: String(error), system: true });
    });
    processHandle.once('close', (status, signal) => {
      clearTimeout(deadline);
      try {
        if (timedOut || signal) cleanBrowserProfile(profile);
      } catch (error) {
        return resolve({ detail: String(error), system: true });
      }
      if (!timedOut && !signal && status === 0 && fs.existsSync(destination)) return resolve(null);
      const syntax = !timedOut && !signal && syntaxDiagnostic(stderr);
      const detail = timedOut ? `Mermaid render timed out after ${timeout / 1000}s`
        : syntax || (signal ? `Mermaid CLI stopped by ${signal}` : `Mermaid CLI exited with code ${status} without an SVG`);
      resolve({ detail, system: !syntax });
    });
  });
}
let browser;
let browserProfile;
let browserTimedOut = false;
const results = [];
const renderedGraphs = new Set();
try {
  // Mermaid 12.0.0 的 Node API 已验证与其 CLI 的业务图质量判定一致。
  const renderMermaid = pkg.version === '12.0.0' ? (await import(pathToFileURL(moduleFile))).renderMermaid : null;
  const batchRendering = typeof renderMermaid === 'function';
  if (batchRendering) {
    browserProfile = fs.mkdtempSync(path.join(output, 'chromium-batch-'));
    browser = await puppeteer.launch({ ...browserOptions, userDataDir: browserProfile });
  }
  const render = batchRendering ? async (source, destination) => {
    let deadline;
    try {
      const rendering = renderMermaid(browser, fs.readFileSync(source, 'utf8'), 'svg', {
        backgroundColor: 'white', viewport: { width: 0, height: 0, deviceScaleFactor: 1 },
        mermaidConfig: { theme: 'default' }, fontEmbed: true,
      });
      const expired = new Promise((_, reject) => {
        deadline = setTimeout(() => {
          browserTimedOut = true;
          reject(new Error(`Mermaid render timed out after ${timeout / 1000}s`));
        }, timeout);
      });
      const { data } = await Promise.race([rendering, expired]);
      fs.writeFileSync(destination, data);
      return null;
    } catch (error) {
      const syntax = !browserTimedOut && syntaxDiagnostic(String(error));
      const detail = browserTimedOut ? `Mermaid render timed out after ${timeout / 1000}s`
        : syntax || 'Mermaid API failed to render SVG';
      return { detail, system: !syntax };
    } finally {
      clearTimeout(deadline);
    }
  } : renderCli;
  const probeSource = path.join(output, 'renderer-probe.mmd');
  const probeOutput = path.join(output, 'renderer-probe.svg');
  fs.writeFileSync(probeSource, 'sequenceDiagram\n    actor A as Caller\n    participant B as Service\n    A->>B: Verify\n');
  fs.rmSync(probeOutput, { force: true });
  const preflight = await render(probeSource, probeOutput);
  if (preflight) throw new Error(`MERMAID_PREFLIGHT_FAILED: ${preflight.detail}`);
  if (!browser) {
    browserProfile = fs.mkdtempSync(path.join(output, 'chromium-inspector-'));
    browser = await puppeteer.launch({ ...browserOptions, userDataDir: browserProfile });
  }
  const page = await browser.newPage();
  await page.setJavaScriptEnabled(false);
  await page.setRequestInterception(true);
  page.on('request', request => /^(data:|about:)/.test(request.url()) ? request.continue() : request.abort());
  for (const { id, diagram } of diagrams) {
    const diagramSha256 = sha(diagram);
    const hash = sha(pkg.version + '\0' + diagram);
    const source = path.join(output, hash + '.mmd');
    const svgPath = path.join(output, hash + '.svg');
    if (!renderedGraphs.has(hash)) {
      fs.writeFileSync(source, diagram);
      fs.rmSync(svgPath, { force: true });
      const failure = await render(source, svgPath);
      if (failure?.system) throw new Error(`MERMAID_RENDERER_FAILED: ${id}: ${failure.detail}`);
      if (failure) {
        results.push({ id, hash, diagram_sha256: diagramSha256, passed: false, render_error: failure.detail });
        continue;
      }
      renderedGraphs.add(hash);
    }
    await page.setContent(fs.readFileSync(svgPath, 'utf8'));
    await page.evaluate(() => document.fonts.ready);
    const metrics = await page.evaluate(() => {
      const svg = document.querySelector('svg');
      if (!svg) throw new Error('Renderer output has no SVG');
      const view = svg.viewBox.baseVal;
      if (![view.x, view.y, view.width, view.height].every(Number.isFinite) || view.width <= 0 || view.height <= 0) {
        throw new Error('Renderer output has invalid SVG geometry');
      }
      svg.style.maxWidth = 'none';
      svg.style.width = view.width + 'px';
      svg.style.height = view.height + 'px';
      const paintOrder = new Map([...svg.querySelectorAll('*')].map((element, index) => [element, index]));
      const box = element => {
        const b = element.getBoundingClientRect();
        return { x: b.x, y: b.y, width: b.width, height: b.height };
      };
      const texts = [...svg.querySelectorAll('text')].flatMap(text => {
        const spans = [...text.querySelectorAll('tspan')].filter(s => !s.querySelector('tspan'));
        return spans.length ? spans : [text];
      }).filter(e => e.textContent.trim()).map(e => {
        // tspan 本身没有 class，需要从所属 text 继承语义分类。
        const owner = e.closest('text') || e;
        const className = (e.getAttribute('class') || '') + ' ' + (owner.getAttribute('class') || '');
        return {
          text: e.textContent.trim(), box: box(e), size: parseFloat(getComputedStyle(e).fontSize), element: e,
          // 控制框、分区和标签文字处于自己的标签区域；框线与生命线从背后经过不算压字。
          frame: /\b(?:loopText|sectionTitle|labelText|noteText)\b/.test(className),
          message: /\bmessageText\b/.test(className),
        };
      });
      // Mermaid 的序号文字属于其 marker 徽标；徽标遮住的早先线条并未穿过可见文字。
      // 仍检查序号与后画图形、其他文字的碰撞和裁切，不能泛化为忽略所有数字。
      for (const text of texts) {
        const label = text.element.closest('.sequenceNumber');
        const marker = label?.previousElementSibling;
        if (marker?.getAttribute('marker-start')?.includes('sequencenumber')) text.badge = marker;
      }
      // 外来 HTML 标签也必须测量，不能因文本不是 SVG text 而漏检。
      for (const e of svg.querySelectorAll('foreignObject *')) {
        if (e.children.length === 0 && e.textContent.trim()) texts.push({
          text: e.textContent.trim(), box: box(e), size: parseFloat(getComputedStyle(e).fontSize), element: e,
        });
      }
      const intersects = (a, b) => a.x + a.width > b.x + 0.75 && b.x + b.width > a.x + 0.75
        && a.y + a.height > b.y + 0.75 && b.y + b.height > a.y + 0.75;
      // 用线段裁剪判定文字框内部是否被穿过；包含文字的框只检查边线，不把内部当碰撞。
      const crosses = (a, b, r) => {
        const left = r.x + 0.75, right = r.x + r.width - 0.75;
        const top = r.y + 0.75, bottom = r.y + r.height - 0.75;
        let lower = 0, upper = 1;
        for (const [p, q] of [[a.x - b.x, a.x - left], [b.x - a.x, right - a.x],
          [a.y - b.y, a.y - top], [b.y - a.y, bottom - a.y]]) {
          if (p === 0) { if (q < 0) return false; }
          else if (p < 0) lower = Math.max(lower, q / p);
          else upper = Math.min(upper, q / p);
          if (lower > upper) return false;
        }
        return true;
      };
      const collisions = [], textOverlaps = [], clipping = [], smallText = [];
      const svgBox = box(svg);
      const selfCalls = [...svg.querySelectorAll('.messageLine0,.messageLine1')]
        .filter(line => line.getAttribute('data-from') && line.getAttribute('data-from') === line.getAttribute('data-to'))
        .map(line => ({ line, actor: line.getAttribute('data-from'), y: Number(line.getAttribute('d')?.match(/^M\s+[-\d.]+[, ]([-\d.]+)/)?.[1]) }));
      for (let i = 0; i < texts.length; i++) {
        const text = texts[i], b = text.box;
        if (b.x < svgBox.x - 0.75 || b.y < svgBox.y - 0.75
            || b.x + b.width > svgBox.x + svgBox.width + 0.75
            || b.y + b.height > svgBox.y + svgBox.height + 0.75) clipping.push(text.text);
        if (text.size < 14 && !text.element.closest('.sequenceNumber')) smallText.push(text.text);
        for (const other of texts.slice(i + 1)) {
          if (text.element.closest('.sequenceNumber') || other.element.closest('.sequenceNumber')) continue;
          // 同一参与者框内的多行身份文本由 Mermaid 分成多个 text 节点；
          // 它们按 tspan 的 dy 分行显示。紧凑的双行样例仍保留碰撞检查。
          const textOwner = text.element.closest('[data-et="participant"]');
          const otherOwner = other.element.closest('[data-et="participant"]');
          if (textOwner && textOwner === otherOwner) {
            const ownerTexts = texts.filter(item => item.element.closest('[data-et="participant"]') === textOwner);
            const ownerRect = textOwner.querySelector('rect.actor');
            const ownerWidth = ownerRect ? box(ownerRect).width : 0;
            if (ownerTexts.length > 2 || ownerWidth > 260
                || ownerTexts.length === 1 && ownerWidth > 240) continue;
          }
          if (intersects(b, other.box)) textOverlaps.push([text.text, other.text]);
        }
      }
      for (const shape of svg.querySelectorAll('line,path,polyline,polygon,rect,circle,ellipse')) {
        if (shape.closest('defs') || typeof shape.getTotalLength !== 'function') continue;
        const style = getComputedStyle(shape);
        if (style.stroke === 'none' || style.visibility === 'hidden' || style.display === 'none') continue;
        const bounds = box(shape);
        // 水平或垂直线的矩形宽/高可为零，预筛选时扩展一个像素。
        const nearby = texts.filter(t => (!t.badge || paintOrder.get(shape) > paintOrder.get(t.badge)) && intersects(t.box,
          { x: bounds.x - 1, y: bounds.y - 1, width: bounds.width + 2, height: bounds.height + 2 }));
        if (!nearby.length) continue;
        const length = shape.getTotalLength(), steps = Math.max(1, Math.ceil(length / 3));
        const matrix = shape.getScreenCTM();
        const point = distance => {
          const p = shape.getPointAtLength(distance);
          return new DOMPoint(p.x, p.y).matrixTransform(matrix);
        };
        const shapeClass = shape.getAttribute('class') || '';
        const frameLine = /\bloopLine\b/.test(shapeClass);
        const actorLine = /\bactor-line\b/.test(shapeClass);
        const activation = /\bactivation\d*\b/.test(shapeClass);
        const actorId = shape.getAttribute('data-id')
          || (activation ? [...svg.querySelectorAll('line.actor-line')].find(line => {
            const value = line.getAttribute('x1');
            const center = Number(shape.getAttribute('x')) + Number(shape.getAttribute('width')) / 2;
            return value !== null && Math.abs(Number(value) - center) <= 0.75;
          })?.getAttribute('data-id') : null);
        const shapeOwner = shape.closest('[data-et="participant"]');
        const participantTextCount = shapeOwner
          ? texts.filter(text => text.element.closest('[data-et="participant"]') === shapeOwner).length : 0;
        // 仅豁免自调用标签的合法贴边；跨列消息仍按实际几何检查激活条与生命线。
        let previous = point(0);
        const hit = new Set();
        for (let step = 1; step <= steps; step++) {
          const next = point(length * step / steps);
          for (const text of nearby) {
            // 参与者矩形包裹自身的多行身份文字，不属于文字压框；
            // 参与者外的线条和其他图形仍继续做几何相交检查。
            const textOwner = text.element.closest('[data-et="participant"]');
            if (shapeOwner && textOwner && shapeOwner === textOwner
                && (participantTextCount > 2 || bounds.width > 260
                    || participantTextCount === 1 && bounds.width > 240)) {
              hit.add(text);
              continue;
            }
            // 控制框/分区标签在自己的框内；消息文字贴着激活条右侧时属于自调用标签，
            // 均不是文字压生命线。普通消息文字仍按真实相交判定。
            if (text.frame && (frameLine || actorLine || activation)) continue;
            if (text.message && frameLine) continue;
            // 自调用标签紧邻自己的激活条；必须把豁免绑定到该参与者的实际回环。
            const selfCall = text.message && (actorLine || activation)
              && selfCalls.find(call => call.actor === actorId
                && Math.abs(call.y - (Number(text.element.getAttribute('y')) + Number(text.element.getAttribute('dy')?.replace('em', '') || 0) * 16)) <= 60
                && Math.abs(text.box.x - bounds.x) <= 20);
            if (selfCall) continue;
            // mmdc 把自调用文案放在激活条右侧约 4~15px；该间距属于
            // 激活条的可读标签区域，不是文字压线。
            if (activation && text.box.x >= bounds.x + bounds.width
                && text.box.x - (bounds.x + bounds.width) <= 20
                && text.box.y + text.box.height > bounds.y && text.box.y < bounds.y + bounds.height) continue;
            // 生命线从消息文案后方延伸；仅豁免紧贴生命线的自调用文案，
            // 跨列消息仍按真实相交判定。
            if (actorLine && text.box.x >= bounds.x
                && text.box.x - bounds.x <= 20
                && text.box.y + text.box.height > bounds.y && text.box.y < bounds.y + bounds.height) continue;
            // Mermaid 的自调用回环画在标签右侧，多行标签会与自身回环顶边相接；
            // 该回环属于本条消息的可读标签区域，与已有激活条豁免保持一致。
            if (/\bmessageLine[01]\b/.test(shapeClass)
                && shape.getAttribute('data-from') && shape.getAttribute('data-from') === shape.getAttribute('data-to')
                && text.box.x >= bounds.x - 4 && text.box.x <= bounds.x + bounds.width + 80
                && text.box.y <= bounds.y + bounds.height && text.box.y + text.box.height >= bounds.y) continue;
            if (!hit.has(text) && crosses(previous, next, text.box)) {
              collisions.push({ text: text.text, shape: shape.tagName, class: shape.getAttribute('class'),
                box: text.box });
              hit.add(text);
            }
          }
          previous = next;
        }
      }
      return { width: view.width, height: view.height, text_count: texts.length,
        marker_labels: texts.filter(t => t.badge).length,
        collisions, text_overlaps: textOverlaps, clipped_text: clipping, small_text: smallText };
    });
    const passed = ![metrics.collisions, metrics.text_overlaps, metrics.clipped_text, metrics.small_text]
      .some(items => items.length);
    results.push({ id, hash, diagram_sha256: diagramSha256, svg: svgPath, passed, ...metrics });
    process.stderr.write(JSON.stringify({ id, passed, collisions: metrics.collisions.length }) + '\n');
  }
} finally {
  try {
    if (browser) {
      const browserHandle = browser.process();
      let closeDeadline;
      try {
        const closing = browser.close().then(() => 'closed', () => 'failed');
        const deadline = new Promise(resolve => {
          closeDeadline = setTimeout(() => resolve('deadline'), browserCloseTimeout);
        });
        const outcome = await Promise.race([closing, deadline]);
        if (outcome !== 'closed' && running(browserHandle)) {
          browserTimedOut = true;
          terminateTree(browserHandle);
        }
        if (outcome === 'failed') browserTimedOut = true;
        if (outcome === 'deadline') await browser.disconnect();
      } finally {
        clearTimeout(closeDeadline);
        if (browserTimedOut) cleanBrowserProfile(browserProfile);
      }
    } else if (browserProfile) {
      cleanBrowserProfile(browserProfile);
    }
  } finally {
    await new Promise(resolve => proxy.close(resolve));
  }
}
const report = { renderer: path.resolve(renderer), mermaid_version: pkg.version, fingerprint,
  inspector_sha256: inspectorHash,
  input: path.resolve(input), input_sha256: createHash('sha256').update(content).digest('hex'),
  passed: results.length === diagrams.length && results.every(r => r.passed), results };
fs.writeFileSync(path.join(output, 'layout-report.json'), JSON.stringify(report, null, 2));
process.stdout.write(JSON.stringify({ passed: report.passed, diagrams: results.length,
  report: path.resolve(output, 'layout-report.json') }) + '\n');
process.exitCode = report.passed ? 0 : 1;
