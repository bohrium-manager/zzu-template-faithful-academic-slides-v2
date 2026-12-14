# 模板忠实且证据可追溯的学术 PPT

将实际论文、图表和指定 PowerPoint 模板组织为可编辑 PPTX，或对已有起始稿进行受控适配。保留真实母版/版式/占位符关系、内嵌讲稿、逐页来源定位、最终 PDF/PNG 和可复核的修改记录。

## 适用边界

输入必须包含真实 `case.json`、任务说明和科研材料；按任务需要提供实际模板和起始稿。页数、字体、图片分辨率和输出结构以当前 `output_contract` 与任务说明为准。示例阈值仅用于合成接口，不得移用到正式案例。

本作品不生成脱离来源的科研图、不替代论文阅读或科学判断。源代码和提交包只含 UTF-8 文本；测试生成的 PPTX/PDF/PNG 位于外部临时目录，不是预制的平台案例答案。

## 环境与安装

- Python 3.10+
- `python-pptx==1.0.2`
- `PyMuPDF==1.26.7`
- `Pillow>=10,<13`
- LibreOffice/soffice（实际 PPTX→PDF）
- fontconfig 的 `fc-match`/`fc-list`（字体风险信号）

```bash
python3 -m pip install -r requirements.txt
export SKILL_DIR=/path/to/this/skill
```

正式运行目录是 `/input`、`/app/work`、`/app/output`。无需账号、网络服务或凭据。源模板和起始稿保持不可变，所有版本写到工作目录。

## 调用顺序

```bash
mkdir -p /app/work/versions /app/output/previews
python3 "$SKILL_DIR/scripts/finalize.py" init \
  --case /input/case.json --out /app/output/result.json
python3 "$SKILL_DIR/scripts/source_index.py" index \
  --pdf SRC1=/input/actual-paper.pdf --out /app/work/source_index.json
python3 "$SKILL_DIR/scripts/template_audit.py" inspect \
  --template /input/actual-template.pptx --out /app/work/template_manifest.json
```

依据实际来源、听众、时间和模板布局编写 `slide_plan.json`，每个正文/图片主张关联证据 ID，并写内嵌讲稿。完整字段与格式规则见 [references/method.md](references/method.md)。

```bash
python3 "$SKILL_DIR/scripts/deck_tool.py" build \
  --template /input/actual-template.pptx --plan /app/work/slide_plan.json \
  --expected-slides ACTUAL_REQUIRED_COUNT --out /app/work/versions/v001.pptx \
  --inspection-out /app/work/v001_inspection.json --evidence-out /app/work/v001_evidence.json
# 将首个可用版本复制到输出目录，result.status 此时仍为 partial。
```

已有起始稿改用 `deck_tool.py edit`，作业必须携带当前 `base_sha256` 和目标 `expected_text_sha256`。布局清单覆盖所有母版；可用唯一 `layout_partname`，或当前模板内的布局索引/唯一名称。

定稿后依次执行：

```bash
python3 "$SKILL_DIR/scripts/template_audit.py" check \
  --template /input/actual-template.pptx --deck /app/output/presentation.pptx \
  --plan /app/work/slide_plan.json --expected-slides ACTUAL_REQUIRED_COUNT \
  --out /app/output/template_format_audit.json
python3 "$SKILL_DIR/scripts/deck_tool.py" bind \
  --deck /app/output/presentation.pptx --plan /app/work/slide_plan.json \
  --out /app/output/evidence_map.json
python3 "$SKILL_DIR/scripts/deck_tool.py" diff \
  --before /input/actual-template-or-start.pptx --after /app/output/presentation.pptx \
  --out /app/output/slide_diff.json
python3 "$SKILL_DIR/scripts/render_audit.py" \
  --deck /app/output/presentation.pptx --output-dir /app/output \
  --expected-slides ACTUAL_REQUIRED_COUNT --report-out /app/output/render_report.json
```

执行者实际打开最终 `contact_sheet.png` 和每页 PNG，对文本适配、字体渲染、图片比例/裁切逐项观察，亲自写 `visual_review.json` 及警告处置。该文件必须绑定当前 PPTX、渲染报告、PDF、联系表和每页预览的哈希。自动检查不会代替此观察。

```bash
python3 "$SKILL_DIR/scripts/finalize.py" check \
  --case /input/case.json --result /app/output/result.json \
  --deck /app/output/presentation.pptx --evidence /app/output/evidence_map.json \
  --source-index /app/work/source_index.json --render-report /app/output/render_report.json \
  --template-audit /app/output/template_format_audit.json --diff /app/output/slide_diff.json \
  --visual-review /app/output/visual_review.json --output-dir /app/output \
  --report-out /app/output/contract_report.json
```

只有原始 `case_id`、原 `output_contract` 全部字段与嵌套类型、模板继承、证据、渲染、视觉观察和警告处置均满足时，才填写 `complete`。有可用文件但未解决硬要求时保留 `partial` 并具体列明限制；无可用稿时标 `failed`。

## 本版相对基线的实质修复

在 Attempt 155144 的公开最终成绩 64.3333 / 100（`outcome=partial`）基线上，本版修复源代码审查和合成执行确定的问题：

1. 原契约数组、字符串、布尔值和整数不再统一初始化为 `{}`；递归检查嵌套对象、required、数组成员和数值类型。
2. 模板格式审计与 before/after diff 成为必需终检输入，旧 deck 哈希、错误路径或受保护部件变化不能通过。
3. 受保护范围包括 `.rels`，可识别母版主题关系变化；XML 规范化避免正常序列化误报。
4. 图片证据从最终 PPTX 实际形状重建，图片哈希、crop、几何及数量不会因跨 run bind 丢失。
5. 最终 PDF、逐页 PNG、联系表必须真实存在且哈希一致；复核完整页码、PDF 页数及页面比例。
6. 增加逐页直接视觉观察与警告处置必需记录，不能以自动 passed 或初始化说明冒充目检。
7. 文本编辑强制起点和形状文本前置哈希；多母版布局枚举；标题移位限制为逐页授权。

## 最小示例与自测

[assets/slide_plan.example.json](assets/slide_plan.example.json) 和 [assets/edit_job.example.json](assets/edit_job.example.json) 是合成接口示例，不是正式案例或研究结果。

```bash
python3 "$SKILL_DIR/scripts/self_test.py" --report-out /tmp/template-skill-self-test.json
```

如要保留实际生成的合成文件供复核：

```bash
python3 "$SKILL_DIR/scripts/self_test.py" \
  --work-dir /tmp/template-skill-synthetic --report-out /tmp/template-skill-self-test.json
```

自测包含真实 LibreOffice 渲染及完整/失败路径。其观察 JSON 是接口测试数据，不证明执行者对正式案例做过目检，也不是平台成绩。正式案例与基础 Agent 对照由平台统一提供。

## 文件导览

- `SKILL.md`：Agent 触发条件、硬约束和执行顺序。
- `references/method.md`：接口、契约、证据、格式审计、异常处理和测试细节。
- `scripts/deck_tool.py`：模板生成、受控编辑、当前文件检查、图片证据绑定和版本 diff。
- `scripts/template_audit.py`：全部母版/布局、占位符、受保护部件、字体、版心和图片格式审计。
- `scripts/render_audit.py`：实际 PPTX→PDF→PNG 和技术检查。
- `scripts/finalize.py`：原契约类型保持和全链 fail-closed 终检。
- `scripts/source_index.py`：真实 PDF 页级来源索引和带坐标的原图裁切。
- `scripts/self_test.py`：可重复执行的合成回归。

## 公开仓库

https://github.com/bohrium-manager/zzu-template-faithful-academic-slides-v2
