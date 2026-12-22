"""Model two RISC-V cores with Ruby and Garnet in SE mode."""

import argparse
from pathlib import Path

import m5
from m5.defines import buildEnv
from m5.objects import (
    AddrRange, Process, RiscvTimingSimpleCPU, Root, SEWorkload,
    SrcClockDomain, System, VoltageDomain,
)
from m5.util import addToPath


HERE = Path(__file__).resolve().parent
SHARED_VA = 0x40000000
SHARED_PA = 0x1FFF0000  # Last 64 KiB of physical memory.
SHARED_SIZE = 0x10000
MEMORY_SIZE = 512 * 1024 * 1024
LINE_SIZE = 64


def ruby_options(args):
    # Start with gem5 defaults.
    addToPath(str(args.gem5_root / "configs"))
    from common import Options
    from ruby import Ruby
    import topologies
    topologies.__path__.insert(0, str(HERE / "topologies"))

    defaults = argparse.ArgumentParser(add_help=False)
    Options.addCommonOptions(defaults)
    Ruby.define_options(defaults)
    options = defaults.parse_args([])
    vars(options).update(
        ruby=True, protocol="MESI_Two_Level", cpu_type="RiscvTimingSimpleCPU", num_cpus=2,
        num_dirs=2, num_l2caches=2, mem_type="SimpleMemory", mem_size="512MiB",
        cpu_clock="1GHz", sys_clock="1GHz", ruby_clock="1GHz",
        l1i_size="32KiB", l1d_size="32KiB", l2_size="128KiB",
        l1i_assoc=2, l1d_assoc=2, l2_assoc=8, cacheline_size=LINE_SIZE,
        network="garnet", topology="MinimalTwoRouter", routing_algorithm=0,
        link_latency=1, router_latency=1,
        inter_node_latency=args.inter_node_latency,
        numa_high_bit=0, xor_low_bit=0, interleaving_bits=0,
        access_backing_store=False,
    )
    return Ruby, options


def create_system(args):
    Ruby, options = ruby_options(args)
    system = System(mem_mode="timing", cache_line_size=LINE_SIZE)
    system.voltage_domain = VoltageDomain(voltage="1.0V")
    system.clk_domain = SrcClockDomain(clock="1GHz", voltage_domain=system.voltage_domain)
    system.mem_ranges = [AddrRange(0, size=MEMORY_SIZE)]
    system.workload = SEWorkload.init_compatible(str(args.binary))
    system.cpu = [RiscvTimingSimpleCPU(cpu_id=i) for i in (0, 1)]

    # Each CPU runs its own SE process.
    for role, cpu in enumerate(system.cpu):
        process = Process(
            pid=100 + role,
            executable=str(args.binary),
            cmd=[str(args.binary), args.test, str(role), str(args.home),
                 str(args.active_cpu)],
            output=str(Path(m5.options.outdir).resolve() / f"cpu{role}.log"),
            errout=str(Path(m5.options.outdir).resolve() / f"cpu{role}.err"),
            maxStackSize="64KiB",
        )
        cpu.workload = process
        cpu.createThreads()
        cpu.createInterruptController()

    # Connect one Ruby sequencer per CPU.
    Ruby.create_system(options, full_system=False, system=system, dma_ports=[])
    system.ruby.clk_domain = system.clk_domain
    for cpu, sequencer in zip(system.cpu, system.ruby._cpu_ports):
        sequencer.connectCpuPorts(cpu)
    for memory in system.mem_ctrls:
        # Keep memory latency fixed as link delay varies.
        memory.latency = "50ns"
        memory.latency_var = "0ns"
        memory.bandwidth = "16GiB/s"
    check_mapping(system)
    return system


def check_mapping(system):
    if len(system.mem_ctrls) != 2 or len(system.ruby.network.ext_links) != 6:
        raise RuntimeError("Expected two memory endpoints and six Ruby controllers")
    if int(system.ruby.block_size_bytes) != LINE_SIZE:
        raise RuntimeError("Ruby block size must equal CPU cache line size")
    for home, memory in enumerate(system.mem_ctrls):
        directory = getattr(system.ruby, f"dir_cntrl{home}")
        for region in [memory.range, *directory.addr_ranges]:
            if (int(region.start), int(region.end)) != (0, MEMORY_SIZE):
                raise RuntimeError("Unexpected physical memory boundaries")
            if [int(x) for x in region.masks] != [64] or int(region.intlvMatch) != home:
                raise RuntimeError("Expected home = (physical_address >> 6) & 1")
        l1 = getattr(system.ruby, f"l1_cntrl{home}")
        l2 = getattr(system.ruby, f"l2_cntrl{home}")
        if int(l1.l2_select_num_bits) != 1 or int(l2.L2cache.start_index_bit) != 7:
            raise RuntimeError("L2 bank selection must agree with directory mapping")
        if bool(l1.enable_prefetch):
            raise RuntimeError("Cold-load experiment requires prefetch disabled")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gem5-root", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--test", choices=["latency", "coherence"], required=True)
    parser.add_argument("--home", type=int, choices=[0, 1], required=True)
    parser.add_argument("--active-cpu", type=int, choices=[0, 1], default=0)
    parser.add_argument("--inter-node-latency", type=int, default=10)
    args = parser.parse_args()
    if buildEnv.get("PROTOCOL") != "MESI_Two_Level":
        parser.error("Use a single-protocol MESI_Two_Level build (see README).")

    m5.ticks.setGlobalFrequency("1THz")
    system = create_system(args)
    root = Root(full_system=False, system=system)
    m5.instantiate()

    # Map both processes to the same physical pages. True enables caching.
    for cpu in system.cpu:
        if not cpu.workload[0].map(SHARED_VA, SHARED_PA, SHARED_SIZE, True):
            raise RuntimeError("Failed to install shared cacheable SE mapping")

    print(f"Target PA = {SHARED_PA + LINE_SIZE * args.home:#x}")
    event = m5.simulate(10_000_000_000)
    print(event.getCause(), event.getCode())
    if event.getCause() != "exiting with last active thread context" or event.getCode() != 0:
        raise SystemExit(1)


if __name__ == "__m5_main__":
    main()
