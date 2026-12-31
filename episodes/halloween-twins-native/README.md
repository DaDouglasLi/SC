# 甘奈・甜花：已认可最终版

最终视频：`output/halloween-native-sharp.mp4`，2026-11-01由用户确认。97.55秒、5853帧、1920×1080／60fps；SHA256：`79cbdef20f7f392f834bb85af9815ee1c533689d6db6b8fb9e83abd3f72a548a`。

保留原作3.6资源、动作进入／relay／循环、原生呼吸及正确口型。甜花从左侧入场；两套资源没有walk。朗读配乐从R01开始、R08语音结束停止，无REC。逻辑舞台1136×640，实际2272×1280取帧，Lanczos缩小。

剧本、project、voices、overrides、selections及FINAL未因整理而改写。19条48kHz PCM16选定声音保留；新增加的production目录记录连续表演组、30fps源裁切、本集知识状态和迁移证据。人物生产资料在`../../characters`。

## 检查与预览

```powershell
& D:\miniconda\python.exe -X utf8 -B scvideo.py verify-final episodes/halloween-twins-native
& D:\nodejs\node.exe episodes/halloween-twins-native/qa/check-native.mjs episodes/halloween-twins-native
& D:\miniconda\python.exe -X utf8 -B scvideo.py preview episodes/halloween-twins-native --port 8768
```

最终登记认可的是完成视频，不会把历史候选approved标志批量改为true。现有配置仍可通过demo编译精确得到原时间轴；production的逐条选择审核要求保持原义。

## 画面重建且声音不变

```powershell
& D:\miniconda\python.exe -X utf8 -B scvideo.py compile episodes/halloween-twins-native --mode demo
& D:\nodejs\node.exe episodes/halloween-twins-native/qa/render-sharp.mjs
& D:\miniconda\python.exe -X utf8 -B episodes/halloween-twins-native/qa/mux-preserved-audio.py
```

输出为`output/rebuild-preserved.mp4`，不覆盖最终版。音轨来自`assets/audio/final-mix.m4a`；已验证与最终版和旧配乐视频的AAC码流及解码音频一致，不依赖旧视频存在。改台词、音乐或时点时，应在新修订中通过正常mux重新混音，不能复用旧音轨。

`.build/render-inputs*.json`等是历史收据，某些原始路径／源码版本现已归档，不能用当前程序去要求旧hash全部匹配。恢复材料位于`../../maintenance/cleanup-2026-11-01/baseline.zip`，有逐文件哈希及原始相对路径。新的验收入口与旧集没有运行依赖。
