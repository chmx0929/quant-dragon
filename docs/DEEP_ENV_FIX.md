# 深度训练环境修复（2026-11-29）

## 问题

原 PyTorch 为 CUDA 版：

    torch 2.7.0+cu128

Windows 应用控制策略阻止加载：

    c10_cuda.dll
    caffe2_nvrtc.dll

即使不用 GPU，import torch 也失败。

## 修复

1. 安装 CPU 版 PyTorch：

    torch 2.7.0+cpu

2. 解决 Anaconda OpenMP 冲突：

    KMP_DUPLICATE_LIB_OK=TRUE

3. 持久化：
   - setx KMP_DUPLICATE_LIB_OK TRUE
   - 新增 E:/anaconda3/Lib/site-packages/sitecustomize.py

## 验证

    python -c "import torch; print(torch.__version__, torch.cuda.is_available())"
    -> 2.7.0+cpu False

## LSTM 冒烟验证

- 序列：20 个交易日 × 8 个日频特征
- 样本：7,443 个候选
- 训练：2024-2025，4,963
- 测试：2026，2,480
- 网络：2 层 LSTM，hidden=32
- 12 epochs

结果：

    val_mse = 0.002827
    Top1 相对上证胜率 = 47.4%
    平均单笔超额 = +0.062%

这只是环境冒烟，不是最终深度模型结果。

## 产物

- research/selection_lab/seq_data.pkl
- research/selection_lab/build_sequences.py
- research/selection_lab/deep_lstm_smoke.py
- research/selection_lab/lstm_smoke_result.json
- data/models/selection_lstm_smoke.pt

## 注意

- 当前只有 CPU，没有 CUDA。
- KMP_DUPLICATE_LIB_OK=TRUE 是 workaround，不是理想的生产级 OpenMP 配置。
- LSTM 冒烟结果明显弱于现有表格模型，不能替代线上。
- 后续可继续训练 GRU / Temporal CNN / Transformer。
