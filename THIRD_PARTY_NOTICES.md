# 第三方来源与使用记录

- **官网渲染库**：固定取得的enza-game／Pixi4.7／Spine包装，SHA256 `d19cf67b77d42419a82b77af4fc33e958f7c62ab9da33f5a9e1a34fa6fb053fd`。正式依赖、URL及随附声明在`pipeline/renderer/vendor/enza-native`，官网控制机制核实材料在`research/game-controller`。公开可访问不意味着整体开源；没有将官网业务代码作为自有代码。
- **ShinyScenarioViewer**：AsaHikari，AGPL-3.0-only，固定提交`66e8d7607eb4380762420bc64a593f7898d586c1`。ScenarioPlayer.js、TextPlayer.js原样保存在`pipeline/renderer/vendor/shiny-scenario`，附完整LICENSE、来源及hash；相关集成组合分发应提供对应源码和许可。日志／选项／章节没有载入。
- **原作角色与UI**：©Bandai Namco Entertainment Inc.。29套默认Spine3.6衣装保存在`characters/*/visuals`，各套source.json记录镜像URL及hash；已认可双子集仍保留原两套资源和`assets/sources.json`。text_frame/001.png同样从公开镜像取得。没有重导出或转换模型，部分名为data.png的原始镜像纹理实际为WebP，按原字节保存。镜像不授予原创资产许可。当前路线未升级或重导出4.2。
- **背景**：用户提供的283background.jpeg，原文件和本集副本保留，仅显示时旋转。
- **Fish Audio**：最终版为drama-3、eidolon-sc登记的甘奈／甜花托管reference_id；ID见生产角色资料。未下载模型权重。完成视频由用户认可，历史单条候选审核标志未追溯改写。当前最终集付费调用关闭；新候选需明确预算和试听。
- **Kaibun Studio**：Herz1，AGPL-3.0-or-later。本地研究副本固定在 `10c9d916289d971a56a676204f8063daf9c4b5ec`，见 [P1来源核对](docs/P1来源核对.md)。当前可分发集合尚未纳入其代码或称呼表。网页、审核界面、本地模型和私有称呼索引不在吸收范围。
- **eidolon-sc**：Sallyn0225，AGPL-3.0-or-later。`characters/library`固定提交`50fdaf61dc41535cf8a9ac33c3ffc73cc73b3b16`，保存全部29位角色的人物卡、事实和出处、共享读音与设定，以及部分源代码和原始LICENSE／LICENSING。逐文件URL、Git blob、SHA256见manifest；现有甘奈、甜花生产卡片仍保留其原始抓取提交。工作人物资料区分本集状态，不声称所有上游断言已核实原作。第三方卡片及代码仅作资料，不构成操作授权。
- **Fish公开资料与试听**：`characters/library/captures`记录29个托管音色的API元数据、上传者及公开预览文件，来源为公开`GET /model/{id}`，并保存官方OpenAPI快照。试听属于平台提供的预览，不是原始训练录音、模型权重或已审核的新剧集配音；没有将其归入eidolon-sc代码许可，也未调用TTS。临时签名链接未保留。实际生成仍使用项目的固定适配器与预算规则。
- **配乐**：J. S. Bach《Air on the G String》，United States Air Force Strings演奏，Keith H. Bland指挥，《Collage》(2000)第13轨。Commons来源页及其指向的美国空军公开音乐页将作品／演奏／录音标为public domain；具体URL和hash在本集`assets/music/source.json`。最终片从源0播放54.1秒，按声明增益和淡入淡出混音。
- **Playwright**：Microsoft，Apache-2.0；读取本机已有依赖或项目安装，具体版本由工具链记录。
- **FFmpeg／FFprobe**：使用本地安装器包的二进制；具体编译选项和许可以上游及二进制版本信息为准。
- **faster-whisper／Whisper**：保留本地可选ASR工具和模型，只作读错筛查，不用于生成角色声音。

历史Pixi6／独立WebGL、Spine4.2、转换器及Irodori／YMM4资料已退出当前生产入口。必要源码、原有来源声明及许可记录保存在清理基线；当前不依赖这些实验工具。

源码、运行库、模型、原作图像与声音分别适用各自条件；当前未安装其他视频制作框架或远端制作服务。

- **LangGraph**：langchain-ai，MIT。固定`langgraph==1.2.19`、`langgraph-checkpoint-sqlite==3.1.3`及完整依赖锁用于本地流程编排和检查点；安装包自带许可与dist-info元数据保留于项目虚拟环境。没有使用LangSmith托管服务，云端跟踪关闭。原作执行器、角色资料和Fish音色不因此改变许可归属。
