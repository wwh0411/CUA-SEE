# State-hook precision and isolated negatives

The synthetic task has three independent obligations: B2 has value 12.5, B2
uses two-decimal formatting, and B3 contains `=2*B2` with value 25.

```bash
python scripts/validate_state_hook.py samples/state_hook_precision
```

The PASS fixture satisfies all three checkpoints. Each `fail_<name>.json`
breaks exactly its named checkpoint. The validator requires the diagonal
failure pattern and returns nonzero on any mismatch. These fixtures demonstrate
the interface, not native application execution or OSWorld-equivalence proof.
