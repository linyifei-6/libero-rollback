# RTMDet-tiny fine-tuning on the LIBERO 40-task 27-class detection labels.
#
# Box-only labels (no masks), so this uses the detection config, not RTMDet-Ins.
# Initialize from the COCO RTMDet-tiny checkpoint; the 80-class head is replaced
# by a 27-class head and re-initialised.
_base_ = '/home/ubuntu/whj/venvs/edge-mmdet/lib/python3.10/site-packages/mmdet/.mim/configs/rtmdet/rtmdet_tiny_8xb32-300e_coco.py'  # noqa: E501

data_root = '/home/ubuntu/whj/workspace/libero-rollback/datasets/libero-40-labels'
classes = (
    'akita_black_bowl', 'alphabet_soup', 'basket', 'bbq_sauce', 'black_book',
    'butter', 'chefmate_8_frypan', 'chocolate_pudding', 'cookies',
    'cream_cheese', 'glazed_rim_porcelain_ramekin', 'ketchup', 'milk',
    'moka_pot', 'orange_juice', 'plate', 'porcelain_mug', 'red_coffee_mug',
    'salad_dressing', 'tomato_sauce', 'white_yellow_mug', 'wine_bottle',
    'desk_caddy', 'flat_stove', 'microwave', 'white_cabinet', 'wooden_cabinet',
)
metainfo = dict(classes=classes)

model = dict(
    bbox_head=dict(num_classes=len(classes)),
    # ``load_from`` already provides COCO weights; do not download the backbone
    # pretrain again (and the server reaches the internet only via proxy).
    backbone=dict(init_cfg=None),
)

train_dataloader = dict(
    batch_size=8,
    num_workers=4,
    dataset=dict(
        data_root=data_root,
        ann_file='annotations/instances_train.json',
        data_prefix=dict(img='images/train/'),
        metainfo=metainfo,
    ),
)
val_dataloader = dict(
    batch_size=8,
    num_workers=4,
    dataset=dict(
        data_root=data_root,
        ann_file='annotations/instances_val.json',
        data_prefix=dict(img='images/val/'),
        metainfo=metainfo,
    ),
)
val_evaluator = dict(ann_file=data_root + '/annotations/instances_val.json')
test_dataloader = val_dataloader
test_evaluator = val_evaluator

load_from = '/home/ubuntu/whj/edge-dist/rtmdet/rtmdet_tiny_det_coco_clean.pth'
max_epochs = 12
train_cfg = dict(max_epochs=max_epochs, val_interval=2)
optim_wrapper = dict(optimizer=dict(lr=0.001))
