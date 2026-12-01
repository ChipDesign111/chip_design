"""Causal 128-sample six-axis feature contract, units g and rad/s.

No centered filtering, future samples, or test-set normalization. Feature
extraction is host-side; this version assumes sensor ingestion is available.
"""
import numpy as np

WINDOW = 128
HOP = 16
SAMPLE_HZ = 50


def extract(window):
    x = np.asarray(window, dtype=np.float64)
    if x.shape != (WINDOW, 6) or not np.isfinite(x).all():
        raise ValueError('Expected 128 finite samples of [ax,ay,az,gx,gy,gz]')
    d = np.diff(x, axis=0)
    groups = [x.mean(0), x.std(0), x.min(0), x.max(0),
              np.sqrt((x*x).mean(0)), np.abs(d).mean(0), d.std(0),
              x[:32].mean(0), x[-32:].mean(0)]
    correlations = []
    for offset in (0, 3):
        for i, j in ((0, 1), (0, 2), (1, 2)):
            a, b = x[:, offset+i], x[:, offset+j]
            correlations.append(np.mean((a-a.mean())*(b-b.mean())) /
                                max(a.std()*b.std(), 1e-8))
    magnitudes = [np.linalg.norm(x[:, :3], axis=1), np.linalg.norm(x[:, 3:], axis=1)]
    return np.concatenate(groups+[np.array(correlations),
                           np.array([v for m in magnitudes for v in (m.mean(), m.std())])]).astype(np.float32)


def normalize(features, mean, std):
    return np.clip((features-mean)/std, -6, 6).astype(np.float32)


class SensorStream:
    """Accept one timestamped sample; emit only at the causal window boundary."""
    def __init__(self, mean, std):
        self.mean, self.std = mean, std
        self.samples = []
        self.count = 0

    def push(self, sample):
        sample = np.asarray(sample, dtype=np.float32)
        if sample.shape != (6,) or not np.isfinite(sample).all():
            raise ValueError('Invalid sensor sample')
        self.samples.append(sample.copy())
        self.samples = self.samples[-WINDOW:]
        self.count += 1
        if self.count >= WINDOW and (self.count-WINDOW) % HOP == 0:
            return normalize(extract(self.samples), self.mean, self.std)
        return None
