"""Export a trained student and replay held-out sensor samples on full SoC RTL.

This is sensor-ingestion simulation, not a physical sensor/FPGA demonstration.
Run from repository root with the compiler's PyTorch Python environment.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from compiler import compile_model
from compiler.stream import simulate_stream
from features import SensorStream, WINDOW, HOP, SAMPLE_HZ, extract, normalize
from model import student
from train import scores


def compare_specialized(package, x, y):
    """Check direct two-pass 64->32->6 against the frozen integer graph.

    Splitting FC2 is mathematically exact. The existing dedicated datapath has
    one positive requantizer; this graph has two distinct integer boundaries.
    Never silently remove a boundary just to enable a faster execution mode.
    """
    from compiler.compiler import quantize, rescale
    first, activation, last = package.nodes
    ratio = first['mult'][0]*activation['mult'][0]/2**(first['shift']+activation['shift'])
    for shift in range(31, -1, -1):
        multiplier = int(round(ratio*2**shift))
        if 0 < multiplier <= 65535:
            break
    def fused(a):
        return np.clip((np.maximum(a,0)*multiplier+((1 << (shift-1)) if shift else 0)) >> shift,0,127).astype(np.int8)
    def original(a):
        q = rescale(a,first['mult'][0],first['shift'])
        return rescale(np.maximum(q,0),activation['mult'][0],activation['shift'])
    bound = min(first['accumulator_bound'],(1 << 21)-1)
    a = np.arange(1,bound+1,dtype=np.int64)
    target = original(a).astype(np.float64)
    lower = np.where(target>0,(target-0.5)/a,-np.inf)
    upper = np.where(target<127,(target+0.5)/a,np.inf)
    il,iu = int(lower.argmax()),int(upper.argmin())
    inp = quantize(x,package.graph['tensors'][package.graph['input']]['scale']).astype(np.int64)
    acc = inp @ first['qweight'].T.astype(np.int64)+first['qbias']
    h,expected_h = fused(acc),original(acc)
    result = rescale(h.astype(np.int64) @ last['qweight'].T.astype(np.int64)+last['qbias'],last['mult'][0],last['shift'])
    expected = rescale(expected_h.astype(np.int64) @ last['qweight'].T.astype(np.int64)+last['qbias'],last['mult'][0],last['shift'])
    return dict(eligible=False, reason='Direct dedicated mode would remove an existing INT8 rounding boundary',
        candidate_mult=multiplier,candidate_shift=shift,
        any_single_ratio_exact=bool(lower[il]<upper[iu]),
        contradictory_ratio_constraints=dict(minimum=float(lower[il]),from_accumulator=int(a[il]),
            maximum_exclusive=float(upper[iu]),from_other_accumulator=int(a[iu])),
        changed_hidden_elements=int((h!=expected_h).sum()),changed_output_frames=int(np.any(result!=expected,axis=1).sum()),
        changed_classifications=int((result.argmax(1)!=expected.argmax(1)).sum()),
        candidate_int8_test=scores(result,y),
        note='Host arithmetic eligibility check; this incompatible candidate was not presented as an equivalent SoC implementation')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--artifacts', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--max-frames', type=int, default=0)
    p.add_argument('--skip-sim', action='store_true')
    p.add_argument('--cpu-frames', type=int, default=64, help='Evenly spaced matching CPU baseline frames; 0 means all')
    p.add_argument('--tail-policy', choices=('cpu', 'npu'), default='npu')
    p.add_argument('--skip-cpu', action='store_true', help='Use only when a matching CPU baseline has already passed')
    args = p.parse_args(); args.out.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(4)
    z = np.load(args.artifacts/'deployment.npz')
    model = student().eval()
    model.load_state_dict(torch.load(args.artifacts/'student_kd.pt', map_location='cpu', weights_only=True))
    calibration = [torch.tensor(x[None]) for x in z['calibration']]
    package = compile_model(model, calibration[0], calibration, resident=True, tail_policy=args.tail_policy)
    cpu = compile_model(model, calibration[0], calibration, resident=True, force_cpu=True)
    weights = {}
    for node in package.nodes:
        if node['op'] == 'linear':
            weights[node['name']+'_weight'] = node['qweight']
            weights[node['name']+'_bias'] = node['qbias']
    np.savez_compressed(args.out/'weights_int8.npz', **weights)
    (args.out/'quant_params.json').write_text(json.dumps(dict(
        tensors={n:dict(scale=t['scale'], shape=t['shape']) for n,t in package.metadata['tensors'].items()},
        nodes=[{k:n[k] for k in ('name','op','mult','shift','weight_scale') if k in n} for n in package.nodes],
        rules=package.metadata['quantization']), indent=2)+'\n')
    test_logits = []
    for x in z['test_x']:
        test_logits.append(package.reference(x[None])[package.graph['output']][0])
    metrics = scores(np.asarray(test_logits), z['test_y'])
    specialized = compare_specialized(package,z['test_x'],z['test_y'])
    (args.out/'specialized_eligibility.json').write_text(json.dumps(specialized,indent=2)+'\n')
    with torch.no_grad(): float_metrics = scores(model(torch.tensor(z['test_x'])).numpy(), z['test_y'])
    replay = np.load(args.artifacts/'replay.npz')
    stream = SensorStream(z['mean'], z['std'])
    samples, ends, labels = [], [], []
    intervals = replay['intervals']
    start = time.monotonic()
    for i, sample in enumerate(replay['samples']):
        x = stream.push(sample)
        if x is None:
            continue
        # Independent offline extraction verifies causal ring-buffer ordering.
        offline = normalize(extract(replay['samples'][i+1-WINDOW:i+1]), z['mean'], z['std'])
        np.testing.assert_array_equal(x, offline)
        samples.append(x); ends.append(i+1)
        matches = intervals[(intervals[:, 3] <= i+1) & (intervals[:, 4] >= i+1)]
        labels.append(int(matches[0, 2]-1) if len(matches) else -1)
    feature_seconds = time.monotonic()-start
    samples = np.asarray(samples, dtype=np.float32); labels = np.asarray(labels)
    integer = np.asarray([package.reference(x[None])[package.graph['output']][0] for x in samples])
    scored = labels >= 0
    replay_metrics = scores(integer[scored], labels[scored])
    length = min(len(samples), args.max_frames) if args.max_frames else len(samples)
    inputs = samples[:length].copy()
    # Include an exact repeated feature input to exercise state reset per request.
    inputs = np.concatenate([inputs, inputs[-1:]], axis=0)
    predictions = integer.argmax(1)
    np.savez_compressed(args.out/'replay_outputs.npz', features=samples, end_samples=ends, labels=labels, predictions=predictions)
    result = dict(dataset_sha256='4ac4ae064227c07045a99551876b54d204837e995e298b6488559e209b3deb09',
        int8_test=metrics, float_test=float_metrics, replay= dict(experiment=int(replay['experiment']),
        sensor_samples=len(replay['samples']), simulated_sensor_seconds=len(replay['samples'])/SAMPLE_HZ,
        feature_frames=len(samples), scored_frames=int(scored.sum()), unannotated_frames=int((~scored).sum()),
        first_window_seconds=WINDOW/SAMPLE_HZ, hop_seconds=HOP/SAMPLE_HZ, accuracy=replay_metrics,
        host_feature_validation_seconds=feature_seconds),
        model=dict(shape=[64,32,12], weight_bytes=2432, bias_bytes=176),
        hardware=dict(code_bytes=package.metadata['code_bytes'], data_bytes=package.metadata['data_bytes'],
            free_bytes=package.metadata['free_bytes'], npu_starts_per_inference=package.metadata['npu_core_starts'],
            tail_policy=args.tail_policy, cpu_fc_macs=sum(n.get('cpu_macs',0) for n in package.nodes),
            stored_weight_bytes=sum(n.get('weight_bytes',0) for n in package.nodes),
            weight_dma_bytes_per_inference=package.metadata['weight_dma_bytes']),
        training_files_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in args.artifacts.iterdir() if p.is_file()},
        simulator='Unchanged main SoC RTL; 10ns simulation clock; idle compressed, 20ns target frequency is a separate conversion')
    (args.out/'evaluation.json').write_text(json.dumps(result, indent=2)+'\n')
    print('INT8 accuracy', metrics['accuracy'], 'macro F1', metrics['macro_f1'],
          'SRAM free', result['hardware']['free_bytes'], 'replay frames', len(samples), flush=True)
    if not args.skip_sim:
        for backend, compiled in [('npu', package), ('cpu', cpu)]:
            if backend == 'cpu' and args.skip_cpu:
                continue
            indices = np.arange(len(inputs))
            if backend == 'cpu' and args.cpu_frames and args.cpu_frames < len(indices):
                indices = np.unique(np.linspace(0, len(inputs)-1, args.cpu_frames, dtype=int))
            print('Simulating', backend, len(indices), 'frames', flush=True)
            result[backend] = simulate_stream(compiled, inputs[indices], args.out/backend)
            result[backend]['source_frame_indices'] = indices.tolist()
            (args.out/'evaluation.json').write_text(json.dumps(result, indent=2)+'\n')
            cycles = [r['compute_cycles'] for r in result[backend]['measured'] if r['boot']==0]
            print(backend, 'PASS compute cycles min/mean/max', min(cycles), float(np.mean(cycles)), max(cycles), flush=True)


if __name__ == '__main__':
    main()
