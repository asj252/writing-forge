<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="writing-forge：写作用的 agent skill——讲解文章的认知审查、忠于原文的简报、README 头图设计">
</p>

# writing-forge

写作用的 agent skill：审查讲解文章能不能让读者建立正确的理解、对学术顶会投稿执行六关审稿与合规对账、把已有报告忠实地做成简报、为 GitHub 仓库设计 README 头图。每个 skill 是一个目录，核心是一份 `SKILL.md`，放进能读取 skill 目录的 agent 宿主即可使用。

> **English.** writing-forge is a set of agent skills for writing and academic publishing: auditing whether an explanatory article builds the right mental model in its intended reader, running a six-gate peer-review and numerical/anonymity submission audit for conference papers (`arr-paper-reviewer` + `conference-submission-auditor`), turning an existing report into source-faithful slides, and designing a static SVG header for a GitHub README. Each skill is a folder with a `SKILL.md`; copy it into the skills directory your agent host reads. Most skills are written in Simplified Chinese; `piaget-article-auditor` is written in English and reports in the user's language.

> 状态：试用版（0.3.1，未发布）。0.2.0 的三个 skill 均由只读公开稿的执行者在陌生样例上跑通并经独立审查（简报 skill 的样例只做到逐页内容表与 Mermaid，没有做到 PPT）；0.3.0 新增的两个顶会审稿与提交审计 skill 已完成派发脚本防覆盖与沙盒降级隔离验证、`conference-submission-auditor` 在真实论文与实验汇总样例上的 `run_codex_submission_audit.sh` 端到端 CLI 实测，以及 `arr-paper-reviewer` 在公开论文与 `lit_kb` 样例上的五节实质审稿验证（`run_opus_c_review.sh` 的真实 CLI 调用需在已安装对应审稿 CLI 工具并具备 `bwrap` 的宿主机执行）。0.3.1 增加投稿前过程残留门禁，内置预检单元测试（23 项）均已通过。短文案新增零回声与开发术语预检门禁，`card_copy_precheck.py` 的 76 项自测均已通过。

## 相关仓库

同一作者的其他 skill 仓库：

- [persona-masks-cn](https://github.com/asj252/persona-masks-cn)：给 AI 助手用的轻量分工规则：小改动直接做，复杂或高风险的才加审查；上下文和记忆分开管，审查者不看方案作者的推理。
- [chinese-math-forge](https://github.com/asj252/chinese-math-forge)：中文数学教材的写作与审查工具：数学严谨性审查、繁英翻译与习题流水线。
- [myst-textbook-forge](https://github.com/asj252/myst-textbook-forge)：用 MyST 写教科书的工具：章节编辑、视觉风格、Python 代码整理与建书印刷。


## 包含的 skill

| skill | 做什么 | 正文语言 |
|---|---|---|
| [`piaget-article-auditor`](piaget-article-auditor/SKILL.md) | 用皮亚杰的同化／调适框架审查**单篇**讲解文章（科普、技术博客、教学讲义、单篇教程；边缘情形含简报稿与逐页草图）：推断目标读者（默认不认识作者团队与内部流程），找出隐性假设（含作者工作区外泄），逐个概念检查铺垫、例子与类比，检查代码与图的作用、第一屏与各单元标题承诺是否兑现（简报稿另查相邻两页能否用一句话过渡），输出一份标明位置、严重度与改法的 Markdown 审查报告 | 英文；报告用提问的语言 |
| [`arr-paper-reviewer`](arr-paper-reviewer/SKILL.md) | 顶会论文投稿**前三关**实质审查（核心宣称与统计证据映射及过度宣称拦截、混淆变量与 Reviewer 2 替代解释排查、项目核心知识库 `lit_kb` / `kb` 竞品撞车与基线完备性审计）：输出标准 ACL ARR / NeurIPS 审稿单与最小补救处方，绑定独立批判者 `c` 执行（附 `scripts/run_opus_c_review.sh` 只读派发脚本） | 简体中文 |
| [`conference-submission-auditor`](conference-submission-auditor/SKILL.md) | 顶会论文投稿**后三关**交付与合规审计（正文数字 ↔ 图表 ↔ 原始 JSON/CSV 三方脚本对账、数学符号定义与边界退化情形及读者认知流审查、双盲匿名零泄漏、必交章节与投稿前审稿过程残留门禁）：附 `scripts/submission_precheck.py` 预检脚本与 `scripts/run_codex_submission_audit.sh` 独立批判者 `c` 派发脚本 | 简体中文 |
| [`source-faithful-slides`](source-faithful-slides/SKILL.md) | 把已有的报告、讲稿或周报做成**忠于原文**的简报：检索设计系统与模板入口（对应 `Presentation-VioletReady-v6` 简报模板与 `Teaching-v2` 教学模板，兼容旧名映射），区分教材／讲稿／简报职责分工，核对模板缺口，先定故事主线再列逐页内容表（附每页备注栏讲稿；不制作 PPT 时保存在内容表对应字段不上屏）与原文去向映射，内部代号换成读者用语、上屏时间统一 24 小时制，执行简报语义色整组组合审查与 `Presentation-VioletReady-v6` 版式规范（三套浅底封面、常规编号徽章／6 胶囊章节进度导航双页眉变体、按需强化焦点外框与母卡内嵌子框 `12–16 px` 呼吸间距），每页 Mermaid 空间排版（附 `block-beta` 的生成与检查脚本），已有插画的逐页安排，定稿前经**双独立 `c` 视野隔离审查**（`c1` 纯屏面冷读 Mermaid 抓「光看 PPT 看不懂」的自明性断层、`c2` 看讲稿＋Mermaid＋源报告抓屏稿联动与忠实度），样张确认后局部迭代，高密度信息卡按抽象阶差与零回声规则撰写，并用 `scripts/card_copy_precheck.py` 预检；不替原文补结论 | 简体中文 |
| [`readme-header-design`](readme-header-design/SKILL.md) | 为 GitHub 仓库的 README 设计静态 SVG 头图：先读仓库、只写有依据的说法，按尺寸、字号与对比度的起点参数出图并渲染预览，按抽象阶差与零回声规则撰写主题和描述，并用 `scripts/card_copy_precheck.py` 预检 SVG 与嵌入片段的 `alt`；不改 README 正文，不提交推送 | 简体中文 |

## 安装

把需要的 skill 目录整个复制到宿主读取 skill 的位置（各宿主一般有用户级与项目级两种 skills 目录，见宿主自己的文档），目录名保持与 `SKILL.md` 里的 `name` 一致：

```bash
git clone https://github.com/asj252/writing-forge.git
SKILLS_DIR="$HOME/path/to/skills"   # 先换成宿主实际读取的 skills 目录
mkdir -p "$SKILLS_DIR"
cp -r writing-forge/piaget-article-auditor "$SKILLS_DIR/"
```

整个目录一起复制：`readme-header-design/` 里的 `THIRD_PARTY_NOTICES.md` 是上游的 MIT 版权与许可声明，必须随该 skill 保留。

skill 以 Markdown 规则与参考文件为主，并附带五种工具（共六个脚本文件）：`source-faithful-slides/scripts/card_copy_precheck.py` 与 `readme-header-design/scripts/card_copy_precheck.py`（同一短文案工具的两个独立安装副本，仅用 Python 标准库检查零回声与开发术语）、`source-faithful-slides/scripts/blockbeta.py`（仅用 Python 标准库生成与检查 Mermaid 草图）、`conference-submission-auditor/scripts/submission_precheck.py`（仅用 Python 标准库扫描双盲匿名泄漏、必交章节标题、收集受保护文件快照与校验审查报告末行判定）、`arr-paper-reviewer/scripts/run_opus_c_review.sh` 与 `conference-submission-auditor/scripts/run_codex_submission_audit.sh`（用于在 Bash 下调用对应独立批判者 CLI 并执行 SHA-256 只读快照校验）。执行时需要的环境与宿主能力：

- 五个 skill 都要能读取待审文稿或仓库，并写出审查报告或产物文件。
- `arr-paper-reviewer` 与 `conference-submission-auditor` 的派发脚本需要 Bash、`python3`（3.10+）以及各自绑定的命令行审查工具与有效授权；两个脚本默认均要求宿主机具备 `bwrap`（bubblewrap）以建立内核级只读文件系统沙盒（缺失时默认以退出码 `3` 拒绝启动，仅在用户明确知情并授权降级时可通过 `ALLOW_DEGRADED_NO_BWRAP=1` 启用 `chmod -R a-w` 只读工作区副本与前后 SHA-256 全量快照比对模式）；`submission_precheck.py` 可单独用 `python3` 离线运行。
- `readme-header-design` 出预览需要一个能把 SVG 渲染成 PNG 的工具（skill 里给了几种可选的命令）。
- `source-faithful-slides` 做到 PPT 这一层需要宿主能读写与预览 PPTX；没有时只交付到逐页内容表与 Mermaid。
- `blockbeta.py` 需要 Python 3。没有 Python 时照参考里的限制手写 Mermaid。
- 两份 `card_copy_precheck.py` 均需 Python 3.9 或更新版本。没有 Python 时按同一口径逐卡核对。

## 已知限制

- `card_copy_precheck.py` 仅依赖 Python 标准库。中文采用无词典的连续字块启发式，「研究生」和「研究生命周期」可能被标记为回声。请结合上下文复核。`--allow-jargon` 每次精确豁免一个已确认可公开的术语，只影响术语扫描，`VS` 等全大写简称区分大小写。
- `source-faithful-slides`：Mermaid 的 `block-beta` 在信息密的页上排版不稳定。实测到的限制（长标签手动换行、嵌套块里不跨列、每行补齐列数、同一层的块一样高、小表格写法）已写进参考，能机械判断的由脚本检查；只在 Mermaid 11.4.1 上实测过，密集页仍建议先拆页。已有插画的规则来自一次简报制作的复盘，PPT 层的插画放置没有在样例里验证。
- `arr-paper-reviewer` 与 `conference-submission-auditor`：派发脚本要求本机或云端具备对应独立批判者 CLI、有效登录授权及默认强隔离模式所需的 `bwrap` 只读沙盒（无 `bwrap` 环境须由用户明确授权 `ALLOW_DEGRADED_NO_BWRAP=1` 方可启用只读副本快照降级模式）；`submission_precheck.py` 负责启发式预检（路径/邮箱/致谢标题泄漏、必交章节标题核查与报告矩阵数学自洽校验），不能替代第四关针对具体实验 JSON/CSV 结构的定制对账脚本。
- `piaget-article-auditor`：严重度的判法已补强，并在定向回归里达标；在不提示判级的新样例上验证执行者能否自己判准，尚未完成。审查质量依赖宿主模型的阅读与判断，报告是给作者的修改建议，不是评分。
- `readme-header-design`：参数是从示例实测得来的起点，不同渲染器的字体回退会影响字宽，出图后要按预览调整。

## 许可与致谢

本仓库以 [Apache-2.0](LICENSE) 发布。

| 部分 | 来源 | 许可 |
|---|---|---|
| `piaget-article-auditor` | 作者新写；方法骨架取自作者自己的教材审查 skill | Apache-2.0 |
| `arr-paper-reviewer` | 作者新写；整合顶会审稿前三关（宣称证据映射、混淆变量与替代解释、知识库竞品对标） | Apache-2.0 |
| `conference-submission-auditor` | 作者新写；整合顶会投稿后三关（三方数值对账、符号退化与认知流、双盲匿名与合规预检） | Apache-2.0 |
| `source-faithful-slides` | 作者自己的 skill，公开时去掉了个人偏好与项目内容，配色改为示例 | Apache-2.0 |
| `readme-header-design` | 改编自 [oil-oil/beautify-github-readme](https://github.com/oil-oil/beautify-github-readme) 的头图指南与 SVG 制作指南（翻译、删改与补充），部分参数来自对其示例 SVG 的实测 | 改编部分遵守上游 MIT 许可，声明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)（skill 目录里也有一份）；作者的改动以 Apache-2.0 发布 |

变更记录见 [CHANGELOG.md](CHANGELOG.md)。
