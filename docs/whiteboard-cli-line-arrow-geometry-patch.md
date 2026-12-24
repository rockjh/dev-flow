# whiteboard-cli 0.2.13 line_arrow 几何补丁（本地渲染器）

## 结论

缺陷在 **本地 whiteboard-cli 0.2.13 的语义 SVG 转换器**，不是 Mermaid 解析器或
飞书画板服务端渲染器。`@larksuite/whiteboard-cli@0.2.13` 的发布包已包含该
本地转换器，但它没有公开的语义 SVG 输出命令；公开的 `--to` 只有 `image`
（PNG）和 `openapi`（原始节点 JSON）。`screenshotSVG()` 是 Skia 栅格路径快照，
不含 `<marker>` / `stroke-dasharray`，不能替代语义 SVG。

线上 `lark-cli whiteboard +export --output-type svg` 调用飞书的
`POST /open-apis/board/v1/whiteboards/{whiteboard_id}/export`，由服务端从
画板节点重新生成 SVG；它不会加载本地 whiteboard-cli 的转换器代码。因此本次
修复仅对**本地安装包的语义 SVG 转换器**生效，**不会改变已写入或新建线上画板
的服务端导出**。不能把本地修复或本地 PNG 成功表述为线上箭头几何已修复。

## 已核实的安装与缺陷位置

实际被 `whiteboard-cli` 命令调用的是全局安装：

- 入口：`C:\Users\306533\AppData\Roaming\npm\whiteboard-cli.cmd`
- 包：`C:\Users\306533\AppData\Roaming\npm\node_modules\@larksuite\whiteboard-cli`
  （`package.json` 为 `@larksuite/whiteboard-cli@0.2.13`；`--version` 返回 `0.2.13`）
- 渲染分块：`dist/chunk.B5pg3CB8.js`（单行压缩文件，共 7,677,460 字节）。
  原始 SHA-256：
  `7663C2D308ABD9C8AB08626717DE1E991C45089442DFA425784C4F90704275B8`。
  这与 npm registry 的 0.2.13 tarball 解包后的字节一致。
- npx 缓存 `C:\Users\306533\AppData\Local\npm-cache\_npx\385ef15cc135a2fd\node_modules\@larksuite\whiteboard-cli`
  也是 0.2.13，分块哈希相同，但 `whiteboard-cli` 的 PATH 指向全局包；本次只修
  全局包，未改 npx 缓存副本。重新 `npm install -g` 或升级覆盖后需要重新运行补丁。

发布包是压缩单行文件，没有附带源码 map 或 TypeScript 源文件。通过把字符串表
解码并建立语法树定位到以下真实实现（原始分块中偏移约在 7.4MB 附近）：

1. **`getArrowLengthMagnification(arrowType, strokeWidth)`** 中
   `case 0x1:return 3.5+ck1;`。箭头类型 `1` 即 `LINE_ARROW`；当线宽
   `strokeWidth <= 1` 时 `ck1 = 2`，否则 `ck1 = 0`。所以线宽 2 时：
   - `getArrowLength(type, 2) = 2 * 3.5 = 7`；
   - `registerArrowMarker(...)` 把这个 7 作为 `<marker refX="7">`；
   - 实线 connector 在 `buildLinePath` 后用 `getArrowLength` 计算尾部 gap，
     生成 `stroke-dasharray="0 0 <pathLen - 7> 7"`。
2. **`buildArrowAttrs(type=1, strokeWidth=2)`** 生成真实 marker path：
   `M 0 -6 L 6 0 L 0 6 M 0 0 L 6 0`，其箭头尖端为 6，不是 7。
   因为 `refX=7` 且实线尾部保留 7，箭头尖相对路径终点偏移 1、尾部有空隙。
3. **`resolveConnectorDasharray(...)`** 已显式指定的虚线样式（例如 Mermaid
   返回消息的 `stroke-dasharray="2 4"`）会直接返回，不经过实线的尾部 gap
   计算；因此修复实线不应改变虚线模式。

最小修复是把 `LINE_ARROW` 分支的放大系数从 `3.5` 改为 `3`：线宽 2 时
`getArrowLength = 2 * 3 = 6`。同一个函数同时被 marker 的 `refX` 与实线
connector 尾部 gap 使用，所以两处一起变为 6；marker path 原本就是 6，无需
修改。其他箭头类型走各自的 `case`，线宽 1 的 `ck1=2` 分支也保持不变。
对原安装字节回放验证：

- 修复前：`refX=7`，marker path 尖 6，实线
  `stroke-dasharray="0 0 227.83999633789062 7"`（线路径长 234.83999633789062）；
- 修复后：`refX=6`，同一 marker path 尖 6，实线
  `stroke-dasharray="0 0 228.83999633789062 6"`；
- 虚线 `stroke-dasharray="2 4"` 的路径长度与模式不变；
- `triangle_arrow`（包括 `-->>` 产生但 arrow style 为 `triangle_arrow` 的
  非 line_arrow 场景）几何不变；因此不要用“所有 `-->>` 都是 line_arrow”的
  假设做验收。

## 补丁的持久化、安装与还原

仓库根脚本 [patch_whiteboard_cli_line_arrow.py](../scripts/patch_whiteboard_cli_line_arrow.py)
是唯一修改安装包分块的入口。它：

- 从 PATH 的 `whiteboard-cli` 启动器或 `--package-dir` 定位安装，并核对
  `package.json` 的名称与版本为 0.2.13；
- 在修改前核对分块完整 SHA-256 是已知原始字节，检查目标常量唯一，
  在修改后再核对完整 SHA-256 是已知补丁字节；未知版本/字节一律拒绝；
- 首次 `--apply` 在同一 `dist/` 写 `.whiteboard-line-arrow-0.2.13.orig` 备份，
  再原子替换（Windows 安装目录替换遇到临时占用时回退为已校验备份后的就地写）；
  重复 `--apply` 是幂等的，不会重复改；
- `--restore` 校验备份 SHA-256 后还原并删除备份；`--check` 只读。

已实际执行并验证安装的全局包处于 `patched` 状态，补丁后分块 SHA-256 为
`1C851A31EF500B82C252FD653F7643AB44A5A11C8481DC1F0D01DA7C02EAADC4`。
备份仍在原 `dist/` 旁边，用于回滚，不是另一个安装副本。

复现/重新安装后应用：

```powershell
Set-Location D:\code\dev-flow
python scripts/patch_whiteboard_cli_line_arrow.py --check
python scripts/patch_whiteboard_cli_line_arrow.py --apply
python scripts/patch_whiteboard_cli_line_arrow.py --restore  # 回滚原安装
```

若 PATH 有多个副本，用 `--package-dir C:\Users\306533\AppData\Roaming\npm\node_modules\@larksuite\whiteboard-cli`
显式指定。脚本只操作传入/解析到的本地包目录；不会联网、不会写画板、不会
自动改 npx 缓存。升级/重装覆盖后重新运行 `--apply`。这是针对 0.2.13 压缩
发布字节的版本锁定补丁，不是可跨版本合并的源码 fork；没有重建或发布 npm 包。

## 测试与实际边界

新增：

- [test_whiteboard_cli_line_arrow_patch.py](../src/test/sequence_diagram_generator/test_whiteboard_cli_line_arrow_patch.py)
- [line_arrow_svg_probe.mjs](../src/test/sequence_diagram_generator/line_arrow_svg_probe.mjs)
- 真实 PageDetail / 原始转换夹具：
  `src/test/sequence_diagram_generator/fixtures/whiteboard-cli-line-arrow-page-detail.{json,raw.json,mmd}`。
  `json` 是原 0.2.13 本地 `--to image` 渲染前捕获的真实 PageDetail（包含
  line_arrow、triangle_arrow、无箭头、虚线与实线；7 个节点，2 个 line_arrow），
  `raw.json` 是修补前用同一 Mermaid 真实 `--to openapi` 得到的节点。捕获只通过
  在临时包副本内插桩读出内存中的本地 PageDetail，没有调用线上接口。

测试的语义 SVG 探针在 Node 独立进程中加载安装包的**临时副本**，停用 CLI
自启动入口并追加一个仅测试用的导出名，调用真实安装分块中的内部 connector
转换器（`cgD`/`Connector.convert`）。它不改写安装包，不手写 marker 或 gap；
SVG 节点树和 marker 由安装包转换器实际生成。`test_original_and_patched_variants_isolate_the_regression`
在临时副本上分别回放原始字节与一个常量的补丁字节，验证修前 7/7 与修后
6/6 的差异、`_line_arrow_problems` 对修前拒绝/修后通过，以及非 line_arrow
节点不受影响。`test_patch_script_roundtrip_on_byte_identical_copy` 用
字节相同的临时副本验证 apply→幂等→restore→原字节回放。

探针还调用公开的本地 `screenshotSVG()`，证实其输出只有 Skia 展开的
`<path>`，没有 `<marker>`、`stroke-dasharray` 或 `marker-end`。这不是语义
SVG 转换器，因此没有伪造一个公开 `--to svg` 入口，也没有改 `--to openapi`
的原始节点格式。CLI 的 `--to openapi` 输出在修补前后同一输入逐节点一致。

### 服务端未修复的证据

没有修改或重画任何线上画板。仓库既有独立子任务导出的最终飞书画板 SVG 证据在
`D:\code\dev-flow\.dsh-tmp\republish-style-9-20261221\evidence\final-verification.json`
与同目录 `final-svg\*.svg`：9 个 SVG 共 76 个 marker，全部 `refX="7"` 且
marker path 为 `M 0 -6 L 6 0 L 0 6 M 0 0 L 6 0`；其中 69 条实线 connector
全部以 `stroke-dasharray="0 0 … 7"` 结尾（另一张图中还可见 `2 4` 虚线）。
该证据还明确记录 `known_geometry_limitations.not_fixed_in_this_task = true`。
这说明平台服务端导出仍输出旧几何；本地打补丁无法改其服务端生成器。
另外 lark-cli 1.0.101 的二进制中可读到
`/open-apis/board/v1/whiteboards/%s/export` 与 `whiteboard +export` 路径。

因此可交付的修复边界是：**本地 whiteboard-cli 0.2.13 语义 SVG 生成器已修复并
有真实回归；线上服务端 SVG 仍可能（据既有实测：仍然）输出 refX=7 / 实线
gap=7。** 现有 `skills/sequence-diagram-generator/scripts/normalize-arrow-svg.mjs`
对独立 SVG 副本的事后修正仍只适用于本地副本，不回写线上；线上验收在获得
飞书服务端修复或经授权且保持原生语义的替代写入路径前应继续如实报告未通过。

测试命令（真实结果）：

```text
python -m pytest -q src/test/sequence_diagram_generator/test_whiteboard_cli_line_arrow_patch.py
7 passed in 71.34s
python -m pytest -q src/test/sequence_diagram_generator/test_arrow_svg.py
5 passed in 0.96s
```

最终应再运行全量默认测试与 `git diff --check`；未 commit/push。
