"""Small deployable sensor classifier and larger distillation teacher."""
from torch import nn


def student(classes=12):
    return nn.Sequential(nn.Linear(64, 32), nn.ReLU(), nn.Linear(32, classes))


def teacher(classes=12):
    return nn.Sequential(nn.Linear(64, 128), nn.ReLU(), nn.Linear(128, 64),
                         nn.ReLU(), nn.Linear(64, classes))


def build_model():
    """Current six-class deployment factory; historical factories remain usable."""
    return student(6)
