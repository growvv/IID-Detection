# 获取 HarmonyOS bundleName 列表与启动 AbilityName

在 HarmonyOS 上通过 HDC 启动应用，通常需要两个关键信息：

- `bundleName`：应用包名（唯一标识）
- `abilityName`：启动入口 Ability（多数应用为 `EntryAbility`，少数需要自定义）

启动命令格式（必要时还需要 `moduleName`）：

```bash
hdc shell aa start -b <bundleName> -a <abilityName> [-m <moduleName>] [-W]
```

注：不同 HarmonyOS 版本/设备对 `aa start` 的参数支持不完全一致，`-W` 在部分设备上可能不支持（可先 `hdc shell aa start -h` 确认）。

## 1) 获取 bundleName 列表

### 1.1 从本项目内置配置导出（推荐）

本项目内置 app 名称到 `bundleName` 的映射在：`phone_agent/config/apps_harmonyos.py` 的 `APP_PACKAGES`。

导出本项目当前“支持的 bundleName 去重列表”：

```bash
python -c "from phone_agent.config.apps_harmonyos import APP_PACKAGES; print('\n'.join(sorted(set(APP_PACKAGES.values()))))"
```

### 1.2 从设备中获取（已安装 / 正在运行）

不同系统版本/设备的命令输出可能略有差异，建议先看帮助：

```bash
hdc shell bm dump -h
```

常见做法：

- 已安装应用列表：通常可用 `hdc shell bm dump -a`（以你的设备 `-h` 输出为准）
- 正在运行应用列表：`hdc shell aa dump -a`（输出中常见 `bundle name [xxx]`）

## 2) 获取某个 bundleName 的启动 AbilityName

### 2.1 用 bm dump 查看该 bundle 的能力信息

```bash
hdc shell bm dump -n <bundleName>
```

该命令通常会输出 JSON（本项目的 `scripts/batch_harmony_app_tester.py` 也依赖它），常见关键信息在：

- `hapModuleInfos[].mainAbility` / `mainElementName`
- `hapModuleInfos[].abilityInfos[]`（包含 `name`、`isLauncherAbility`、`visible`、`type/abilityType` 等字段）

快速筛关键字段（Windows/PowerShell 可用 `findstr`）：

```bash
hdc shell bm dump -n <bundleName> | findstr /i "mainAbility mainElementName moduleName isLauncherAbility visible abilityType type name"
```

### 2.2 选择“启动入口 Ability”的经验规则

优先级建议：

1. `mainAbility`（或 `mainElementName`）且能在 `abilityInfos[].name` 中匹配到
2. `abilityInfos[]` 中 `isLauncherAbility=true` 的 `name`
3. 仍无法确定时先试 `EntryAbility`

验证是否正确：

```bash
hdc shell aa start -b <bundleName> -a <abilityName> [-W]
hdc shell aa dump -l
```

## 3) 本项目内置的 bundleName -> abilityName 映射

- 默认：未特殊声明的应用统一使用 `EntryAbility`
- 特例：`phone_agent/config/apps_harmonyos.py` 的 `APP_ABILITIES`（仅列出“不是 EntryAbility”的应用）
- 完整导出（本项目当前内置 bundle 去重后的全量映射）：`docs/harmonyos_bundle_ability_map.json`

如需重新生成 `docs/harmonyos_bundle_ability_map.json`（例如更新了 `APP_PACKAGES` / `APP_ABILITIES`）：

```bash
python -c "import json; from phone_agent.config.apps_harmonyos import APP_PACKAGES, APP_ABILITIES; bundles=sorted(set(APP_PACKAGES.values())|set(APP_ABILITIES.keys())); m={b: APP_ABILITIES.get(b,'EntryAbility') for b in bundles}; open('docs/harmonyos_bundle_ability_map.json','w',encoding='utf-8').write(json.dumps(m,ensure_ascii=False,indent=2,sort_keys=True)+'\n')"
```

## 4)（可选）自动检查并建议更新 Ability 映射

`scripts/batch_harmony_app_tester.py` 提供 `--check-launch`：会对 bundle 执行 `bm dump` 推断 `bm_main_ability`，并在结果里给出建议的 `APP_ABILITIES` 更新片段（输出到 `docs/deploy/batch_app_test/`）。

```bash
python scripts/batch_harmony_app_tester.py --check-launch --apps <bundle1,bundle2>
```
