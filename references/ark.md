# 火山方舟视频生成（可选）

有豆包工作内置视频工具时，可以直接按主流程生成素材。这里提供独立的火山方舟 API 通道，需要 Python 3.10 及以上版本、已开通的兼容模型和自己的方舟账户。提交会把提示词与选填的素材 ID 发给方舟，费用由该账户承担。脚本不登录豆包，也不读取浏览器会话。

## 先预检一条

以下命令只在 GitHub 完整源码根目录运行，豆包导入包不含这个脚本。将 `BATCH` 替换为已有 `jobs.json` 的批次目录，路径含空格时加引号。

```powershell
python scripts/ark.py BATCH --id A01
```

默认只检查本地计划，无需密钥，不联网、不写文件。省略 `--id A01` 会选择整批。预检无法验证账户权限、素材授权、模型可用性或实际价格。

| 模式 | 每条新建任务数 | 下载到编号目录的素材 |
| --- | ---: | --- |
| `single` | 1 | `raw.mp4`，11 秒 |
| `shots` | 3 | `01.mp4`、`02.mp4`、`03.mp4`，分别为 4、5、4 秒 |

均请求 4:3、720p、静音。分镜分别生成，人物和场景连续性仍需看画面。脚本会提示并跳过 `edit` 以及 `image` 非空的任务，不上传本地文件。跳过的条目需另行补齐素材。

## 人像与授权

- 纯文本任务将 `asset` 和 `image` 留空。
- 若需指定成年人物，使用方舟预置虚拟人像图片，或经本人授权、完成真人认证并已入库的图片。把 `asset://<素材ID>` 填到 `asset`，`image` 留空。方舟不支持直接上传包含真人人脸的普通参考图片或视频。
- 提示词里用“图片1”指代人物。脚本原样发送提示词，把素材 ID 单独放入 `image_url.url`，角色为 `reference_image`。请先核实自己有权使用该素材。

## 确认费用和范围后再提交

在本机用安全的方式配置环境变量 `ARK_API_KEY` 和 `ARK_MODEL`。前者放方舟密钥，后者放已开通且支持上述参数的 Seedance 模型 ID，也可用 `--model` 覆盖模型。密钥不要写入命令、批次、聊天或分发包。

```powershell
python scripts/ark.py BATCH --id A01 --submit
```

`--submit` 允许为所选范围内全部缺失且没有记录的镜头新建任务。脚本逐镜头处理，出错即停。下载后用 `python scripts/finish.py BATCH --id A01` 整片，再检查九宫格和视频。下载时仅检查响应、可用的长度信息及 MP4 文件标记。

## 中断后怎么继续

保留编号目录中的 `ark-raw.json` 或 `ark-01.json` 等记录。它们只保存请求摘要和任务 ID，不保存密钥、提示词或签名下载地址。

- **已有 ID** 时，用同一模型、原批次和原命令续跑。脚本只查询该 ID 并下载，保留已有非空文件。每 10 秒查询一次，单次等待上限 30 分钟。请尽快下载，官方说明视频地址有效期为 24 小时，普通任务 ID 有效期为 7 天。
- **记录中 `id` 为 `null`** 时，先确认没有另一进程正在提交，再到方舟核对是否已创建。确认找到对应任务后，备份记录，仅将 `id` 改为该任务 ID 字符串并续跑。未核实前不要移走记录或另批重发。
- **失败、取消、过期或记录有误** 时，不会自动新建替代任务。核对方舟记录和费用后，如确需再次付费生成，请保留原批次，仅为需要重做的条目另建批次。改模型或提示词也应另存批次。
- 脚本拒绝自动跳转。遇到下载异常可保留原 ID，在方舟核对并手动下载到对应文件名。

## 核验与离线测试

协议依据为火山引擎官方的[创建视频生成任务](https://docs.volcengine.com/docs/ark/create-video-generation-task-api?lang=zh)、[查询视频生成任务](https://docs.volcengine.com/docs/ark/get-video-generation-task-api?lang=zh)、[视频生成教程](https://docs.volcengine.com/docs/ark/video-generation-tutorial?lang=zh)和[便利创作含肖像视频](https://docs.volcengine.com/docs/ark/seedance-portrait-asset-guide?lang=zh)。

```powershell
python -B -m unittest discover -s tests -p test_ark.py -v
```

测试使用模拟响应，未向方舟发起真实生成请求。
