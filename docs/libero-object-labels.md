# LIBERO 40-task 物体标签集

对应 [`reanchor-edge-model-plan.md`](reanchor-edge-model-plan.md) 工作包 3 的监督标签定义。
计划里最初写的 7 类只是**重点类别**；实际测试的 40 个任务出现的物体远多于 7 类。

## 来源与解析

- 来源：`bddl_files/{libero_goal,libero_object,libero_spatial,libero_10}/*.bddl`
  （4 个 suite × 10 个任务 = 40）。
- 解析 `(:objects ...)`（可操作物体）和 `(:fixtures ...)`（场景固定物）两个块。
- BDDL 里 `moka_pot_1 - moka_pot` 的右值是**类别**，左值是实例；仿真 body 名以实例名
  开头（如 `moka_pot_1_main`），因此用"最长实例前缀 → 类别"映射。

## 统计结果

共 **33 种类型**：22 个可操作物体 + 11 个场景固定物。

### 可操作物体（22）

| 类别 | 出现任务数 |
|---|---:|
| akita_black_bowl | 21 |
| alphabet_soup | 9 |
| basket | 13 |
| bbq_sauce | 6 |
| black_book | 1 |
| butter | 8 |
| chefmate_8_frypan | 1 |
| chocolate_pudding | 7 |
| cookies | 10 |
| cream_cheese | 19 |
| glazed_rim_porcelain_ramekin | 10 |
| ketchup | 9 |
| milk | 8 |
| moka_pot | 2 |
| orange_juice | 8 |
| plate | 22 |
| porcelain_mug | 3 |
| red_coffee_mug | 2 |
| salad_dressing | 6 |
| tomato_sauce | 9 |
| white_yellow_mug | 3 |
| wine_bottle | 11 |

### 场景固定物（11）

| 类别 | 出现任务数 | 是否正类 |
|---|---:|---|
| flat_stove | 22 | ✅ |
| wooden_cabinet | 20 | ✅ |
| microwave | 1 | ✅ |
| white_cabinet | 1 | ✅ |
| desk_caddy | 1 | ✅ |
| table | 20 | ❌ 背景 |
| wine_rack | 11 | ❌ 背景 |
| floor | 10 | ❌ 背景 |
| living_room_table | 5 | ❌ 背景 |
| kitchen_table | 4 | ❌ 背景 |
| study_table | 1 | ❌ 背景 |

### 按 suite 分布

| suite | 任务数 | 可操作物体 | 固定物 |
|---|---:|---|---|
| goal | 10 | akita_black_bowl, cream_cheese, plate, wine_bottle | flat_stove, wooden_cabinet, table(背景), wine_rack(背景) |
| spatial | 10 | akita_black_bowl, cookies, glazed_rim_porcelain_ramekin, plate | flat_stove, wooden_cabinet, table(背景) |
| object | 10 | alphabet_soup, basket, bbq_sauce, butter, chocolate_pudding, cream_cheese, ketchup, milk, orange_juice, salad_dressing, tomato_sauce | floor(背景) |
| l10 | 10 | akita_black_bowl, alphabet_soup, basket, black_book, butter, chefmate_8_frypan, chocolate_pudding, cream_cheese, ketchup, milk, moka_pot, orange_juice, plate, porcelain_mug, red_coffee_mug, tomato_sauce, white_yellow_mug, wine_bottle | desk_caddy, flat_stove, microwave, white_cabinet, wooden_cabinet, kitchen_table/living_room_table/study_table/wine_rack(背景) |

goal/spatial 的物体全部包含在 27 个正类内（`akita_black_bowl`、`plate`、
`cream_cheese`、`wine_bottle`、`cookies`、`glazed_rim_porcelain_ramekin` 以及
`flat_stove`、`wooden_cabinet`）。

因此**训练/评测正类 = 27 类**（22 物体 + 5 任务固定物），背景 6 类只用于排除。
抽屉、炉灶旋钮/炉盘等部件归并到父类 `wooden_cabinet` / `flat_stove`，不单列。

## 文件与用法

- 标签定义：[`configs/libero-object-labels.yaml`](../configs/libero-object-labels.yaml)
- 评测脚本按类别统计：

```bash
PYTHONPATH=experiments python experiments/edge_perception/evaluate_gt.py \
  --run runs/<gt-run> --out runs/<gt-run>/gt_eval_cat --device 0
```

`evaluate_gt.py` 会读取 `--libero-home` 下对应任务的 BDDL，自动建立实例→类别映射，
输出每个类别的"中心被检测框覆盖"比例；背景类自动排除。

## 重新生成

```python
import re, glob, collections
root = "/home/ubuntu/whj/work/assets/LIBERO/libero/libero/bddl_files"
for suite in ("libero_goal", "libero_object", "libero_spatial", "libero_10"):
    for f in glob.glob(f"{root}/{suite}/*.bddl"):
        text = open(f).read()
        for key in ("objects", "fixtures"):
            m = re.search(r"\(:" + key + r"(.*?)\)\s*\(:", text, re.S)
            # parse "instance - type" lines
```

## 监督标签生成（GT v2）

`--dump-ground-truth` 现在会在每个记录步渲染 agentview 分割图，把 geom 映射到 body，
写出每步每个 body 的 2D 框（`ground_truth.jsonl` v2 的 `boxes` 字段）。框由分割像素的
min/max 得到，等价于实例掩膜的包围框。

导出为训练标签：

```bash
python scripts/export_detection_labels.py \
  --run runs/<gt-run> --out datasets/<name> --stride 5 --val-every 5
```

- `images/{train,val}/*.jpg` + `labels/{train,val}/*.txt`（YOLO 格式：
  `class cx cy w h`，归一化）；
- `dataset.yaml`（ultralytics 可直接用）+ `stats.json` / `stats.md`；
- **按任务划分** train/val（同一任务的所有帧只进一侧），符合计划"不随机拆相邻帧"的要求；
- 只保留 27 个正类，背景 6 类丢弃。

4 个 L0 任务的小样例：`datasets/libero-l0-labels/`（441 图 / 3466 框 / 16 类）。

全量 40 任务数据集：`datasets/libero-40-labels/`（**2,945 图 / 16,620 框 / 27 类**，
按任务划分 2,576 train / 368 val）。同一物体的多个 body 会按实例合并成一个框。

## 掩膜版（GT v3 / RTMDet-Ins）

`datasets/libero-40-masks-20261210/`：40 任务 × seed0，**1,588 图 / 8,928 框**，
`--val-mode coverage` 使 **27/27 类**都进入 val；COCO 标注带多边形 `segmentation`。
GT v3 还记录每步目标谓词真值（`atoms`）、`grasp_truth` 与 `camera.json`。
RTMDet-Ins 12 epochs：segm mAP 0.604 / mAP50 0.685。

## 局限

- 这是**类别级**清单；每个任务的实例数量/位置由 BDDL 决定。
- 关系谓词（on/in/grasped…）不在本标签集内，属于后续关系规则/分类头。
- 仿真 GT 目前提供 body 中心，用于定位覆盖；框/掩膜级标签生成是下一步。
