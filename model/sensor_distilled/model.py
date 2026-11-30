"""Small deployable sensor classifier and larger distillation teacher."""
from torch import nn


def student():
    return nn.Sequential(nn.Linear(64, 32), nn.ReLU(), nn.Linear(32, 12))


def teacher():
    return nn.Sequential(nn.Linear(64, 128), nn.ReLU(), nn.Linear(128, 64),
                         nn.ReLU(), nn.Linear(64, 12))
