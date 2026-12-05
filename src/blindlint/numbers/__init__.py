"""Numbers with provenance: check that the numbers printed in a paper match the result files they came from.

- `values`: parse printed numbers ("93.4\\%", "$1.2\\times10^{-3}$") and compare them with a result at the printed
  precision.
- `results`: load result files (JSON, JSONL, CSV, W&B exports, TensorBoard event files) into flat keys.
- `tfevents`: a small reader for TensorBoard event files, so no TensorFlow or TensorBoard install is needed.
- `latex`: find `\\pfnum` and `\\pfresults` in LaTeX source, and the cells of tables.
"""
