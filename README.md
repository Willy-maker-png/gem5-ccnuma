# Two-node ccNUMA in gem5

This two-node RISC-V model uses **gem5 v25.1.0.1**, Ruby's `MESI_Two_Level` protocol, and Garnet to study cache-coherent non-uniform memory access (ccNUMA).

Two experiments trace how a write invalidates the other core's cached copy and measure the extra cycles needed to read a remote cache line.

## Repository layout

gem5-ccnuma/
├── README.md
├── docs/
│   └── presentation.pdf
├── topologies/
|   └── MinimalTwoRouter.py
├── workload/
|   └── helpers.h
|   └── link.ld
|   └── start.S
|   └── verify.c
├── minimal_se.py
├── run_all.py
└── verify_results.py

## Quick start

On Ubuntu 24.04 or Ubuntu under WSL2, run the following from the repository root. The runner expects a single-protocol `MESI_Two_Level` build at `~/gem5/build/RISCV_MESI/gem5.opt`. If needed, [build gem5 first](#build-gem5).

```bash
sudo apt install gcc-riscv64-linux-gnu
python3 run_all.py
```

The runner uses only the Python standard library. It compiles the RV64 workload, runs **22 independent simulations**, and checks the results. A successful run prints `PASS (22 cases)` and saves the results in `results/<timestamp>/`.

To try four latency cases and both coherence cases, select one link delay.

```bash
python3 run_all.py --link-latencies 10 --out results/quick
```

To recheck the saved logs without running gem5 again, use `python3 verify_results.py results/quick`.

- Set `--gem5-root` to the directory containing `configs/ruby/Ruby.py`. Use `--gem5` to select a different executable.
- Each simulation has a 180-second timeout. Use `--timeout 600` for slower machines.
- Choose a new or empty directory for `--out` to keep previous runs intact.

## Architecture

Each node has one `RiscvTimingSimpleCPU`, private L1 instruction and data caches of 32 KiB each, one 128 KiB bank of the shared L2, a directory controller, and a `SimpleMemory` endpoint. Two unidirectional links connect the Garnet routers, one in each direction.

The CPUs and Ruby run at 1 GHz. The two memory endpoints provide 512 MiB in total, with a fixed latency of 50 ns each.

In syscall emulation (SE) mode, both processes map the same 64 KiB region starting at virtual address `0x40000000` to physical address `0x1fff0000`. Each cache line holds 64 bytes. Bits 0–5 select a byte within the line, and bit 6 selects its home node.

```python
home = (physical_address >> 6) & 1
```

| Physical address | Home node | CPU 0 | CPU 1 |
| --- | ---: | --- | --- |
| `0x1fff0000` | 0 | Local | Remote |
| `0x1fff0040` | 1 | Remote | Local |

## Experiments

### Cache coherence

The workload runs once per home node with a fixed 10-cycle link delay. The cores use flags on separate cache lines and RISC-V `fence` instructions to order accesses to a shared variable, `X`.

| Step | CPU 0 | CPU 1 |
| ---: | --- | --- |
| 1 | Reads 0 | |
| 2 | | Reads 0 |
| 3 | Writes 42 | |
| 4 | | Reads 42 |
| 5 | Reads 42 | |
| 6 | | Writes 84 and reads it back |
| 7 | Reads 84 | |

The verifier checks the read values and L1 state transitions. Once both cores hold a Shared copy, each write must invalidate the peer's copy before the writer enters the Modified state. The verifier uses `PacketId` to track packets for `X` across the routers and confirm delivery.

### Local and remote latency

The full sweep covers two CPUs, two home nodes, and five link delays. In each case, one CPU reads 64 distinct cold cache lines. A 128-byte stride skips every other line, keeping all 64 loads on the same home node. Each load must produce a directory `Fetch` followed by `Memory_Data`.

The verifier takes the median of the 64 Ruby Sequencer `Seq Done` cycle counts. For each CPU, remote loads must take longer than local loads. As link delay increases, the local median must stay constant and the remote median must rise.

**Reference results (cycles)** from the original experiment, slide 14. This packaged version still needs an end-to-end gem5 run.

| One-way link delay | 10 | 20 | 30 | 40 | 50 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Local load | 89 | 89 | 89 | 89 | 89 |
| Remote load | 128 | 168 | 208 | 248 | 288 |

In the original runs, each 10-cycle increase in link delay added 40 cycles to a remote load. Local loads stayed at 89 cycles. These results apply to this fixed workload and cache-line mapping. SE mode does not model Linux NUMA scheduling or page migration.

## Inspect the results

| File | What to look for |
| --- | --- |
| `latency_sweep.csv` | Local and remote Ruby medians for both CPUs at each link delay |
| `latency.csv` | Ruby and CPU medians for each case. CPU timings include the overhead of the `rdcycle` measurement sequence. |
| `coherence_home0_link10/state_trace.txt` | L1, L2, and directory transitions for `X` on home node 0 |
| `network_trace.txt` | Packet scheduling, inter-router transfers, and delivery for the target addresses |
| `command.txt`, `config.ini`, `trace.log` | Exact command, simulated configuration, and raw trace for each case |

The CSV files are in the run directory. If a case fails, check `simulation.log`, `cpu0.log`, and `cpu1.log` in its subdirectory.

**Source files** · [Topology](topologies/MinimalTwoRouter.py) · [Workload](workload/verify.c) · [System configuration](minimal_se.py) · [Runner](run_all.py) · [Verifier](verify_results.py)

## Build gem5

For a fresh install, run the following commands from the repository root. Skip the clone step if you already have gem5 v25.1.0.1 at `~/gem5`.

```bash
sudo apt update
sudo apt install build-essential git pre-commit scons python3-dev python3-venv m4 zlib1g-dev \
  libprotobuf-dev protobuf-compiler libprotoc-dev libgoogle-perftools-dev \
  libboost-all-dev pkg-config libpng-dev libelf-dev gcc-riscv64-linux-gnu
git clone --depth 1 --branch v25.1.0.1 https://github.com/gem5/gem5.git ~/gem5
(
  cd ~/gem5 &&
  scons defconfig build/RISCV_MESI build_opts/RISCV &&
  scons setconfig build/RISCV_MESI USE_MULTIPLE_PROTOCOLS=n \
    RUBY_PROTOCOL_MI_example=n RUBY_PROTOCOL_MESI_Two_Level=y PROTOCOL=MESI_Two_Level &&
  scons build/RISCV_MESI/gem5.opt -j2
)
```

Once the build finishes, run `python3 run_all.py` from the repository root.

See the gem5 documentation on [building gem5](https://www.gem5.org/documentation/general_docs/building), [MESI Two Level](https://www.gem5.org/documentation/general_docs/ruby/MESI_Two_Level/), and [debugging with ProtocolTrace](https://www.gem5.org/documentation/learning_gem5/part3/MSIdebugging/).

## Presentation

[View project slides (PDF)](docs/presentation.pdf)

The slides cover the system architecture, cache
coherence verification, and NUMA latency experiments.
