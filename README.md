# 得物服装批量套图

按款号生成 SANBAISTUDIO® 样例版式的灰底方图、灰底长图，以及每个颜色的正反面白底图。支持服装 PSD、白底 JPG 和透明 PNG。样例版式的标志已随 Skill 打包。

## 在 Codex 里使用

解压 ZIP，将整个 `dewu-apparel-cover` 文件夹放进 `~/.codex/skills/`，保留其中的 `SKILL.md`、`scripts/` 和 `assets/`。在 Codex 中发送下面这句，路径替换成你的素材目录。

> 用 $dewu-apparel-cover 处理 `/Volumes/DAS/测试`，按款号输出完整套图。

相机原始文件名也能处理。Codex 会先看缩略图，识别同色的正反面，再生成配对清单。商品 PSD 有透明衣服图层时优先用 PSD，白底 JPG 可直接处理。复杂背景需先提供白底或透明底素材。

## 成品规格

| 成品 | 尺寸 | 命名示例 |
|---|---|---|
| 灰底方图 | 3000 × 3000 | `S2640031-c5.1.jpg` |
| 灰底长图 | 3000 × 4000 | `S2640031-c5.1 2.jpg` |
| 第 1 色正面白底 | 3000 × 3000 | `S2640031-y1.jpg` |
| 第 1 色背面白底 | 3000 × 3000 | `S2640031-d1.jpg` |

灰底 `#ECECEC`，白底 `#FFFFFF`，JPG 使用 sRGB。灰底两种比例分别排版，多色展示由 `y1` 到最后一色从前往后叠放，后层依次向右错开。长图文件名里的 `2` 前有一个半角空格。颜色编号默认按正面拍摄文件顺序，也可以在清单中调整。每款 1 色出 4 张，2 色出 6 张，3 色出 8 张，5 色出 12 张。

```text
素材目录/
└── 套图成品/
    └── S2640031/
        ├── S2640031-c5.1.jpg
        ├── S2640031-c5.1 2.jpg
        ├── S2640031-y1.jpg
        ├── S2640031-d1.jpg
        ├── S2640031-y2.jpg
        └── S2640031-d2.jpg
```

默认在素材目录内新建 `套图成品`，同名目录存在时使用 `套图成品 2` 等新目录。可用 `--output` 指定另一处新目录。各款源文件保留在原处。

## 在终端运行

下面的命令在解压后的 `dewu-apparel-cover` 文件夹内执行。需要 `uv` 和 Python 3.12 或更新版本，首次运行会下载图像处理依赖。

素材已经按 `款号-yN`、`款号-dN` 命名时，直接运行。

```zsh
uv run --script scripts/dewu_batch.py render "/Volumes/DAS/测试"
```

只有 `FU6A…` 等相机编号时，先生成缩略图和路径清单。`--output` 使用一个尚未创建的目录。

```zsh
uv run --script scripts/dewu_batch.py inspect "/Volumes/DAS/测试" --output ./素材预览
```

看预览中同色的正面和背面，从 `素材预览/inventory.json` 复制对应素材路径，写入 `pairs.json`。数组第一组对应 `y1/d1`，第二组对应 `y2/d2`。示例里的文件名须换成实际素材路径。

```json
{
  "S2640031": [
    {"front": "s2640031/黑色/FU6A0170.psd", "back": "s2640031/黑色/FU6A0173.psd"},
    {"front": "s2640031/白色/FU6A0180.psd", "back": "s2640031/白色/FU6A0181.psd"}
  ]
}
```

先试跑可以核对增加到五色的叠放效果，或确认浅色衣服在白底上的裁切边缘。最后一条命令会把已核验的试跑图保存到素材目录的成品文件夹。

```zsh
uv run --script scripts/dewu_batch.py render "/Volumes/DAS/测试" --manifest ./pairs.json --output ./试跑成品
uv run --script scripts/dewu_batch.py inspect ./试跑成品 --finished --output ./成品预览
uv run --script scripts/dewu_batch.py publish "/Volumes/DAS/测试" ./试跑成品
```
