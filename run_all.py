"""Build the workload once and run each case in a fresh gem5 process."""

import argparse
import configparser
import os
import shlex
import subprocess
from datetime import datetime
from pathlib import Path

from verify_results import verify

HERE = Path(__file__).resolve().parent


def build_workload(cc, out):
    # Start at _start without libc.
    command = [
        cc, "-march=rv64im_zicsr", "-mabi=lp64", "-O2", "-std=c11",
        "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-fno-pic", "-fno-pie", "-msmall-data-limit=0", "-nostdlib", "-static",
        "-Wall", "-Wextra", "-Wl,--no-relax", "-Wl,--build-id=none",
        "-Wl,-T,link.ld", "start.S", "verify.c", "-o", str(out / "verify.rv64"),
    ]
    (out / "build.txt").write_text(shlex.join(command) + "\n")
    subprocess.run(command, cwd=HERE / "workload", check=True)


def simulate(args, test, cpu, home, link):
    if test == "latency":
        name = f"latency_cpu{cpu}_home{home}_link{link}"
    else:
        name = f"coherence_home{home}_link{link}"
    print("Running", name, flush=True)
    folder = args.out / name
    folder.mkdir()
    command = [
        str(args.gem5), f"--outdir={folder}", "--listener-mode=off",
        "--debug-flags=ProtocolTrace,RubyNetwork", "--debug-file=trace.log",
        str(HERE / "minimal_se.py"), "--gem5-root", str(args.gem5_root),
        "--binary", str(args.out / "verify.rv64"), "--test", test,
        "--active-cpu", str(cpu), "--home", str(home),
        "--inter-node-latency", str(link),
    ]
    (folder / "command.txt").write_text(shlex.join(command) + "\n")
    log = folder / "simulation.log"
    with log.open("w") as output:
        try:
            subprocess.run(command, stdout=output, stderr=subprocess.STDOUT,
                           timeout=args.timeout, check=True)
        except subprocess.TimeoutExpired:
            raise SystemExit(f"Timeout after {args.timeout}s. See {log}")
        except subprocess.CalledProcessError:
            raise SystemExit(f"gem5 failed. See {log}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gem5-root", type=Path, default=os.getenv("GEM5_ROOT", "~/gem5"))
    parser.add_argument("--gem5", type=Path, help="Override the gem5 executable")
    parser.add_argument("--link-latencies", nargs="+", type=int, default=[10, 20, 30, 40, 50])
    parser.add_argument("--cc", default="riscv64-linux-gnu-gcc")
    parser.add_argument("--timeout", type=int, default=180, help="Seconds per case")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    args.gem5_root = args.gem5_root.expanduser().resolve()
    if not (args.gem5_root / "configs/ruby/Ruby.py").is_file():
        parser.error("--gem5-root must contain configs/ruby/Ruby.py")
    if not args.gem5:
        args.gem5 = args.gem5_root / "build/RISCV_MESI/gem5.opt"
    args.gem5 = args.gem5.expanduser().resolve()
    if not args.gem5.is_file() or not os.access(args.gem5, os.X_OK):
        parser.error(f"Cannot run {args.gem5}. Set --gem5 or see README.")
    links = sorted(args.link_latencies)
    if min(links) < 1 or len(set(links)) != len(links) or args.timeout < 1:
        parser.error("Use distinct positive link delays and a positive timeout.")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    args.out = (args.out or HERE / "results" / stamp).expanduser().resolve()
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error(f"Refusing to overwrite {args.out}")
    args.out.mkdir(parents=True, exist_ok=True)
    print("Results:", args.out, flush=True)
    build_workload(args.cc, args.out)
    (args.out / "links.txt").write_text(" ".join(map(str, links)) + "\n")

    for home in (0, 1):
        simulate(args, "coherence", 0, home, 10)
    for link in links:
        for cpu in (0, 1):
            for home in (0, 1):
                simulate(args, "latency", cpu, home, link)
    verify(args.out)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, configparser.Error, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Error: {error}")
