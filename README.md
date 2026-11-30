# 退会账号的资料托管与限案归还

`records/` 中的资料供线下核对。人员、地点、设备和材料均为合成代号。每份 JSON 是对象数组，`id` 在文件内唯一。时间使用同一业务时钟的相对分钟。班次、证明或任命的结束时刻不计入有效时段。资料中没有标注结束时间的任职或限期表示尚未登记结束。

- `actors.json` 存放退出账号、本人核验及代办人员。
- `records.json` 存放材料版本、保存期限、争议保全。
- `requests.json` 存放本人和单位申请及既往派发。

采用 Python 3.11.2 标准库。可以在项目目录运行：

```sh
python3 -m unittest -v
python3 inspect_records.py
```

查看单个来源可用 `--source`，切换一组资料目录可用 `--directory`。这个入口仅核对已经提供的记录编号。

## 办理

`handover/` 是本地办理程序，`handover_cli.py` 是它的命令行入口；两者都只读原始资料，进展写到单独的 `--state` 状态文件。不带 `--state` 时每次从原始资料重新开始，适合临时核对。

```sh
# 本人重新核验后续办原申请（只核验本人，尚未定归还范围）
python3 handover_cli.py --state run.json renew --request personal-1 --at 50

# 约定归还日：协会复核身份与材料范围，批准可办理的项
python3 handover_cli.py --state run.json review --request personal-r1 \
    --by contact-new --at 50 --items pay-r2

# 受托方在领取时核对领取人、获批版本与逐项已核实状态后派发
python3 handover_cli.py --state run.json dispatch --request personal-r1 \
    --at 50 --custodian reviewer --recipient subject-w

# 派发正在办理（42 分钟开始）时收到保全：保全先到即暂停对应部分
python3 handover_cli.py --state run.json dispatch --request personal-r1 \
    --at 50 --started-at 42 --custodian reviewer --recipient subject-w

# 原公司的共享申请只留给正式接替的联系人重申
python3 handover_cli.py --state run.json restate --request company-1 \
    --by contact-new --at 50

# 登记、解除争议保全；期满未保全的材料退出可发状态
python3 handover_cli.py --state run.json add-hold --record shift-t \
    --reason claim-10 --from 45
python3 handover_cli.py --state run.json release-hold --hold hold-r1 --at 61
python3 handover_cli.py --state run.json archive-expired --at 70

# 本人查询实际发出的范围；安全经办查询原身份依据与处置事实
python3 handover_cli.py --state run.json released-to --actor subject-w
python3 handover_cli.py --state run.json disposition --custodian reviewer \
    --record pay-r1 --at 70
```

### 办理规则

- **账号与代办**：退出账号在用工结束时刻起不能再操作原单位资料。本人副本申请由本人在有效核验期内重新核验后续办；原单位的共享申请不能由个人续办，只能由正式接替的联系人在其任职有效期内重申。
- **两次复核**：约定归还日，协会复核身份与材料范围（`review`），受托保管方在领取时复核领取人、获批版本与逐项已核实状态（`dispatch`）；两个角色不能由同一人兼任。
- **逐项判断**：一次派发按材料逐项决定，只有此刻仍可合法领取的项进入回执，其余逐项给出暂停原因：已发出、保管期满、争议保全、版本已变、不在批准范围。
- **争议保全**：只暂停被保全的那一版，其他材料照常处理。保全在派发办理开始后、发出之前先到，对应部分暂停；派发开始前已解除的保全不再暂停。取消保全后只对仍可合法领取的部分重新开放。
- **期满处置**：超过保管期且未保全的材料退出可发状态。解除保全时才知道已过期的材料，处置事实记在保全记录上；已发出并留有回执的部分保留原样，不删除、不改写为已收回。
- **查询**：本人只能查发给自己的副本范围；安全经办在材料退出可发状态后仍可查原身份依据、保全与派发处置事实。

所有记录只含代号和相对分钟，不写入真实会员资料。
