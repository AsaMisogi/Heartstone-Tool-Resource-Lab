"""按客户端时间轴合成试听和导出；主语音完整，配音每轨最多 15 秒。"""
import math
from pathlib import Path

import numpy as np
import soundfile as sf


def mix_samples(main_path, companion_paths, destination, main_delay=0):
    """按最高输入采样率输出；单声道复制至双声道，峰值超限时统一衰减。

    不分别归一化音轨，保留素材间原有响度差。配音在读取时即限制帧数，
    避免长音乐文件占用大块内存；逐条累加，不建立音轨 × 时长的大数组。
    不同采样率通过线性插值上采样，原始素材单独导出仍保持原采样率。
    """
    # 兼容普通路径输入；新调用方显式传入事件坐标系中的起始秒数。
    tracks = [(Path(main_path), main_delay)]
    gains = [0.0]  # 主语音不施加偏移；配套按各自的 dB 值换算线性振幅。
    for item in companion_paths:
        path, delay = (Path(item['path']), item['delay']) if isinstance(item, dict) else (Path(item), 0)
        if path != Path(main_path) and (path, delay) not in tracks:
            tracks.append((path, delay))
            gains.append(validate_gain(item.get("gain_db", 0)) if isinstance(item, dict) else 0)
    if any(type(delay) not in (float, int) or not math.isfinite(delay) or not 0 <= delay <= 60 for _, delay in tracks):
        raise ValueError('音轨起始时间必须为 0 至 60 秒的有限数值')
    paths = [p for p, _ in tracks]
    infos = [sf.info(p) for p in paths]
    if any(i.channels not in (1, 2) for i in infos):
        raise ValueError('合并导出仅支持单声道和双声道素材；请关闭合并导出保留原声道')
    rate = max(i.samplerate for i in infos)
    channels = max(i.channels for i in infos)
    lengths = [i.frames / i.samplerate if n == 0 else min(15, i.frames / i.samplerate)
               for n, i in enumerate(infos)]
    starts = [round(delay * rate) for _, delay in tracks]
    mixed = np.zeros((max(1, max(start + round(length * rate) for start, length in zip(starts, lengths))), channels), dtype=np.float32)
    for n, (path, info) in enumerate(zip(paths, infos)):
        data, _ = sf.read(path, frames=-1 if n == 0 else 15 * info.samplerate,
                          dtype='float32', always_2d=True)
        if not len(data):
            continue
        if info.samplerate != rate:
            positions = np.arange(round(len(data) * rate / info.samplerate)) * info.samplerate / rate
            data = np.column_stack([np.interp(positions, np.arange(len(data)), data[:, c])
                                    for c in range(info.channels)]).astype(np.float32)
        start = starts[n]
        mixed[start:start + len(data)] += data * (10 ** (gains[n] / 20))  # NumPy 将单声道广播到双声道。
    peak = float(np.max(np.abs(mixed)))
    gain = min(1.0, 0.98 / peak) if peak else 1.0
    mixed *= gain
    sf.write(destination, mixed, rate, subtype='PCM_16')
    return {'sample_rate': rate, 'channels': channels, 'gain': gain,
            'companion_limit_seconds': 15, 'tracks': [str(p) for p in paths],
            'start_seconds': [delay for _, delay in tracks], 'gain_db': gains}


def validate_gain(value):
    """偏移限定为 -30～+12 dB；拒绝布尔值、NaN 和无限值，避免污染音频缓存。"""
    if type(value) not in (int, float) or not math.isfinite(value) or not -30 <= value <= 12:
        raise ValueError('音量偏移必须为 -30 至 +12 dB 的有限数值')
    return float(value)
