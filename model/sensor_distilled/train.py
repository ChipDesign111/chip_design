"""Train on HAPT raw signals with held-out people; exactly one CUDA device.

Example: CUDA_VISIBLE_DEVICES=<one UUID> python train.py --data data/hapt --out results/run1
Data: UCI dataset 341, Reyes-Ortiz et al. (2015), CC BY 4.0.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import time

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from features import WINDOW, HOP, extract, normalize
from model import student, teacher


def scores(logits, labels):
    pred = logits.argmax(1)
    matrix = np.zeros((logits.shape[1], logits.shape[1]), dtype=int)
    np.add.at(matrix, (labels, pred), 1)
    recall = matrix.diagonal()/np.maximum(matrix.sum(1), 1)
    precision = matrix.diagonal()/np.maximum(matrix.sum(0), 1)
    f1 = 2*precision*recall/np.maximum(precision+recall, 1e-12)
    return dict(accuracy=float((pred == labels).mean()), macro_f1=float(f1.mean()),
                per_class_recall=recall.tolist(), confusion=matrix.tolist(), samples=len(labels))


def prepare(data):
    rows, ys, subjects, experiments, ends = [], [], [], [], []
    intervals = np.loadtxt(data/'RawData/labels.txt', dtype=int)
    for path in sorted((data/'RawData').glob('acc_exp*_user*.txt')):
        exp, person = map(int, re.findall(r'\d+', path.stem))
        raw = np.concatenate([np.loadtxt(path), np.loadtxt(path.with_name(path.name.replace('acc_', 'gyro_')))], axis=1)
        labels = np.full(len(raw), -1)
        for _, _, activity, first, last in intervals[intervals[:, 0] == exp]:
            # HAPT label sample positions are 1-based, inclusive.
            labels[first-1:last] = activity-1
        for end in range(WINDOW, len(raw)+1, HOP):
            if labels[end-1] < 0:
                continue  # Unannotated gaps are NOT a learned background class.
            rows.append(extract(raw[end-WINDOW:end])); ys.append(labels[end-1])
            subjects.append(person); experiments.append(exp); ends.append(end)
    return tuple(np.asarray(a) for a in (rows, ys, subjects, experiments, ends))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--epochs', type=int, default=180)
    p.add_argument('--seed', type=int, default=20261130)
    p.add_argument('--classes', type=int, choices=(6,12), default=6)
    args = p.parse_args(); args.out.mkdir(parents=True, exist_ok=True)
    random.seed(args.seed); np.random.seed(args.seed); torch.manual_seed(args.seed)
    torch.set_num_threads(4)
    if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
        raise RuntimeError('Expose exactly one CUDA GPU with CUDA_VISIBLE_DEVICES')
    torch.use_deterministic_algorithms(True)
    device = torch.device('cuda:0')
    print(json.dumps(dict(gpu=torch.cuda.get_device_name(0), torch=torch.__version__, seed=args.seed)), flush=True)
    cache = args.out/'features.npz'
    if cache.exists():
        z = np.load(cache); x, y, people, exp, end = (z[n] for n in ('x', 'y', 'people', 'exp', 'end'))
    else:
        x, y, people, exp, end = prepare(args.data)
        np.savez_compressed(cache, x=x, y=y, people=people, exp=exp, end=end)
    keep=y<args.classes
    x,y,people,exp,end=(a[keep] for a in (x,y,people,exp,end))
    official_train = set(np.loadtxt(args.data/'Train/subject_id_train.txt', dtype=int))
    validation_people = {5, 16, 23, 29}
    train = np.isin(people, sorted(official_train-validation_people))
    val = np.isin(people, sorted(validation_people)); test = ~np.isin(people, sorted(official_train))
    assert not np.any(train & val) and not np.any(train & test) and not np.any(val & test)
    mean, std = x[train].mean(0), np.maximum(x[train].std(0), 1e-4)
    x = normalize(x, mean, std)
    tx = torch.tensor(x[train], device=device); ty = torch.tensor(y[train], dtype=torch.long, device=device)
    vx = torch.tensor(x[val], device=device); vy = y[val]
    counts = np.bincount(y[train], minlength=args.classes)
    weights = torch.tensor(1/np.maximum(counts, 1), dtype=torch.float32)[ty.cpu()]
    reports = {}
    models = {}
    start = time.monotonic()
    for name in ('teacher', 'student_ce', 'student_kd'):
        torch.manual_seed(args.seed+(0 if name == 'teacher' else 1))
        net = (teacher(args.classes) if name == 'teacher' else student(args.classes)).to(device)
        optim = torch.optim.AdamW(net.parameters(), lr=0.002, weight_decay=0.001)
        scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optim, args.epochs, eta_min=0.0001)
        best, state = -1, None
        if name == 'student_kd':
            with torch.no_grad(): soft = F.softmax(models['teacher'](tx)/3, dim=1)
        for epoch in range(args.epochs):
            net.train()
            order = torch.multinomial(weights, len(ty), replacement=True).to(device)
            for ids in order.split(512):
                logits = net(tx[ids]); ce = F.cross_entropy(logits, ty[ids])
                loss = ce if name != 'student_kd' else 0.5*ce+0.5*9*F.kl_div(F.log_softmax(logits/3, dim=1), soft[ids], reduction='batchmean')
                optim.zero_grad(set_to_none=True); loss.backward(); optim.step()
            scheduler.step(); net.eval()
            with torch.no_grad(): metric = scores(net(vx).cpu().numpy(), vy)
            if metric['macro_f1'] > best:
                best = metric['macro_f1']; state = {k: v.detach().cpu().clone() for k, v in net.state_dict().items()}
                best_epoch = epoch+1
            if (epoch+1) % 30 == 0: print(name, epoch+1, 'val_f1', round(metric['macro_f1'], 4), flush=True)
        net.load_state_dict(state); net.eval(); models[name] = net
        torch.save(state, args.out/(name+'.pt'))
        with torch.no_grad():
            reports[name] = dict(selected_epoch=best_epoch, validation=scores(net(vx).cpu().numpy(), vy),
                test=scores(net(torch.tensor(x[test], device=device)).cpu().numpy(), y[test]))
        print(name, json.dumps(reports[name]), flush=True)
    np.savez_compressed(args.out/'deployment.npz', mean=mean, std=std, calibration=x[train][::max(1, train.sum()//256)],
                        test_x=x[test], test_y=y[test], test_people=people[test], test_exp=exp[test], test_end=end[test])
    # Preserve one entire held-out experiment, including unannotated intervals.
    chosen = int(sorted(set(exp[test]))[0])
    acc = next((args.data/'RawData').glob('acc_exp%02d_user*.txt' % chosen))
    raw = np.concatenate([np.loadtxt(acc), np.loadtxt(acc.with_name(acc.name.replace('acc_', 'gyro_')))], axis=1).astype(np.float32)
    np.savez_compressed(args.out/'replay.npz', samples=raw, intervals=np.loadtxt(args.data/'RawData/labels.txt', dtype=int)[np.loadtxt(args.data/'RawData/labels.txt', dtype=int)[:, 0] == chosen], experiment=chosen)
    report = dict(dataset='UCI HAPT 341 raw signals', classes=args.classes, seed=args.seed, epochs=args.epochs,
        input='128 past samples, 50 Hz, hop 16; host-side 64 features', label='activity at last sample; gaps excluded from scoring',
        train_people=sorted(int(v) for v in official_train-validation_people), validation_people=sorted(validation_people),
        test_people=sorted(set(int(v) for v in people[test])), counts={n: np.bincount(y[m], minlength=args.classes).tolist() for n,m in [('train',train),('validation',val),('test',test)]},
        gpu=torch.cuda.get_device_name(0), torch=torch.__version__, training_seconds=time.monotonic()-start,
        distillation=dict(temperature=3, ce_weight=0.5, kl_weight=0.5), models=reports,
        files_sha256={f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in args.out.glob('*.pt')})
    (args.out/'metrics.json').write_text(json.dumps(report, indent=2)+'\n')


if __name__ == '__main__':
    main()
