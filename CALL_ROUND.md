# 指挥短号的办理字段

原 HTTP 与轮次登记见 README.md。短号请求使用相同的 JSON 和状态码约定。

## 发行候选号

`POST /issue` 保留 `draft` 和 `revision`，可附 `calls` 对象。键是该稿声部，值是该声部的声明数组。每条声明形如 `{"cue":"X","phrase":"initial:soprano","position":2,"digits":[1,3]}`。

`cue` 是谱务指定的稿内提示身份，为非空字符串。一次发行的同一声部每个身份至多一条。`position` 为整数，含原句首尾。`digits` 为非空候选号集合，用 1 至 9 的 JSON 整数数组表示。声明的声部、句和音隙须符合所选发行修订。声明无效返回 400，整次发行不成立。`GET /read?issue=谱号&voice=声部` 的固定版面以 `calls` 数组回读该声部的声明。未声明提示的声部和旧谱在短号领用时均按空表处理。

## 开启、领用与查询

| 调用 | 输入 | 成功结果 |
| --- | --- | --- |
| `POST /call-round` | `run` | 为尚无实领记录的已登记开放轮次开启短号，返回 `run` 和 `policy` |
| `POST /handout` | 短号轮次沿用 `run`、`voice`、`issue`，另传非空 `request` | 原领件字段及 `printed` 数组，每项有 `cue`、`digit`、`phrase`、`position` |
| `GET /call-round` | `run` | `run`、`policy`、说明确定选号顺序的非空字符串 `allocation_order`，以及 `current` 数组，其中每个已领声部有一份当前领件 |
| `GET /call-round` | `run` 和 `digit` | `cue` 和 `holders`。每个持有人有 `voice`、`handout_id`、`issue`、`digit`、`phrase`、`position` |
| `GET /call-handout` | `handout_id` | 当时签出的完整短号领件，与成功领用的响应一致 |

全服务采用一种口径，`common` 为共号，`aliases` 为别号。`digit` 作为查询参数取十进制 1 至 9。`holders` 中的 `digit` 是各自纸上的实际号码。短号领谱请求号在同一轮次内区分成功办理。同号同声部同谱号重取旧领件，成功号换声部或谱号返回 409。无解返回 409，当次没有新的实领记录，所有在手领件保持原样。闭场后的查号使用最终在手领件，收场清单按原接口顺序列出全部实领，包含之前换下的纸谱。没有现行对应号码或查不到指定短号领件时返回 404。

## 样例

高声部领旧谱，X 只能印 1。低声部来领另一版，X 只能印 2，Y 可印 1 或 3。选共号时，低声部领用冲突且原领件保持。选别号时，低声部领到 X→2、Y→3。喊 1 或 2 都找到两份 X，喊 3 只找到低声部的 Y。

`python3 -B -m examples.call_round prepare` 使用隔离库，经原 HTTP 接口完成普通轮，并输出按实际版面生成的发行请求。功能完成后，`python3 -B -m examples.call_round verify` 会继续办理短号轮并核对领用、喊号和收场。命令有断言失败时以非零状态退出。

`.pointwise-runtime.json` 记录版本 1 的 API 运行约定。`setup` 是准备命令列表，`start`、`verify`、`demo` 是从项目根目录运行的参数数组。启动器为本机监听地址及端口提供 `POINTWISE_HOST`、`POINTWISE_PORT`，初始化完成后 `GET /health` 可查就绪。原回归及普通演示仍由清单执行。
