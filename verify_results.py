"""Check CPU logs and gem5 traces for a saved run."""

import argparse
import configparser
import csv
import re
from collections import defaultdict
from pathlib import Path
from statistics import median

BASE = 0x1FFF0000
BOTH = {(0, 1), (1, 0)}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def field(line, name):
    match = re.search(rf"\b{name}=(\d+)", line)
    check(match, f"Missing Garnet field {name}")
    return int(match[1])


def read_trace(folder, addresses, link):
    # Identify inter-router links from config.ini.
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.optionxform = str
    with (folder / "config.ini").open() as stream:
        cfg.read_file(stream)
    directions = {}
    for name in cfg["system.ruby.network"]["int_links"].split():
        wire = cfg[name]
        src = int(cfg[wire["src_node"]]["router_id"])
        dst = int(cfg[wire["dst_node"]]["router_id"])
        check(int(wire["latency"]) == link, "Wrong link latency")
        directions[wire["network_link"]] = (src, dst)
    check(set(directions.values()) == BOTH, "Expected links 0->1 and 1->0")

    events = defaultdict(list)
    packets = {}
    crossed = defaultdict(set)
    sent, received = set(), set()
    expected, transfers = set(), set()
    with (folder / "trace.log").open() as trace, \
         (folder / "state_trace.txt").open("w") as states, \
         (folder / "network_trace.txt").open("w") as network:
        for line in trace:
            # ProtocolTrace starts with tick, ID, component and event.
            fields = line.split(None, 4)
            if len(fields) == 5 and fields[2] in ("Seq", "L1Cache", "L2Cache", "Directory"):
                tick, node, device, event, rest = fields
                address = re.search(r"0x[0-9a-fA-F]+", rest)
                if address and int(address[0], 16) in addresses:
                    states.write(line)
                    if "Stall" not in rest:
                        pa = int(address[0], 16)
                        events[pa].append((int(node), device, event, rest.strip()))
                continue

            # Match link transfers to physical addresses by PacketId.
            packet = re.search(r"\bPacketId=(\d+)", line)
            if not packet:
                continue
            pid = packet[1]
            if "Scheduling at " in line and " Message:" in line:
                address = re.search(r"\baddr\s*=\s*\[?(0x[0-9a-fA-F]+)", line)
                if not address or int(address[1], 16) not in addresses:
                    continue
                pa = int(address[1], 16)
                packets[pid] = pa
                src = field(line, "Src Router")
                dst = field(line, "Dest Router")
                flit = field(line, "Id")
                sent.add((pid, flit, field(line, "Dest NI")))
                if src != dst:
                    expected.add((pid, flit, src, dst))
                network.write(line)
            elif pid in packets and "Transmission will finish at " in line:
                for name, (src, dst) in directions.items():
                    if f" {name}:" in line:
                        crossed[packets[pid]].add((src, dst))
                        transfers.add((pid, field(line, "Id"), src, dst))
                        network.write(line)
            elif pid in packets and ("Recieved flit:" in line or "Received flit:" in line):
                ni = re.search(r"\.netifs(\d+):", line)
                check(ni, f"Missing destination NI for packet {pid}")
                received.add((pid, field(line, "Id"), int(ni[1])))
                network.write(line)
    check(set(packets.values()) == addresses, "Missing target packets in RubyNetwork")
    check(sent == received, "Flit delivery does not match NI scheduling")
    check(expected == transfers, "Wrong or missing inter-router transfer")
    return events, crossed


def check_coherence(logs, events):
    for cpu, log in enumerate(logs):
        values = re.findall(r"^OBS .* value=(\d+)$", log, re.MULTILINE)
        check(values == ["0", "42", "84"], f"CPU {cpu} read {values}")

    # CPU 1 reads back 84 before CPU 0 reads it.
    requests = [(cpu, text.split()[-1]) for cpu, dev, event, text in events
                if dev == "Seq" and event == "Begin"]
    check(requests == [(0, "LD"), (1, "LD"), (0, "ST"), (1, "LD"),
                       (0, "LD"), (1, "ST"), (1, "LD"), (0, "LD")],
          "Unexpected load/store order")

    done = [cpu for cpu, dev, event, _ in events if dev == "Seq" and event == "Done"]
    check(done == [cpu for cpu, op in requests], "Incomplete coherence requests")
    state = ["I", "I"]
    changes = []
    for cpu, device, event, text in events:
        if device != "L1Cache":
            continue
        before, after = text.split(">", 1)
        state[cpu] = after.split()[0]
        if state == ["S", "S"] and not changes:
            changes.append("shared")
        if event == "Inv" and state[cpu] == "I":
            changes.append(f"I{cpu}")
        if state[cpu] == "M" and before.strip() != "M":
            changes.append(f"M{cpu}")
    check(changes == ["shared", "I1", "M0", "I0", "M1"], f"L1 events: {changes}")
    check(state == ["S", "S"], f"Final states: {state}")


def check_latency(log, events, crossed, cpu, home):
    samples = re.findall(r"^SAMPLE .* index=(\d+) offset=(\d+) cycles=(\d+)$",
                         log, re.MULTILINE)
    check(len(samples) == 64 and "samples=64 checksum=0" in log, "Incomplete samples")
    ruby_cycles, cpu_cycles = [], []
    for i, (index, offset, cycles) in enumerate(samples):
        pa = BASE + 64 * home + 128 * i
        check(int(index) == i and BASE + int(offset) == pa, f"Bad sample {i}")
        check(crossed[pa] == (set() if cpu == home else BOTH), f"Wrong path at {pa:#x}")
        seq = [(node, event, text) for node, dev, event, text in events[pa] if dev == "Seq"]
        check(len(seq) == 2 and seq[0][:2] == (cpu, "Begin") and seq[0][2].endswith(" LD")
              and seq[1][:2] == (cpu, "Done"), f"Expected one LD at {pa:#x}")
        done = re.search(r"(\d+) cycles$", seq[1][2])
        check(done and 0 < int(done[1]) <= int(cycles), f"Invalid cycles at {pa:#x}")
        memory = [event for _, dev, event, _ in events[pa]
                  if dev == "Directory" and event in ("Fetch", "Memory_Data")]
        check(memory == ["Fetch", "Memory_Data"], f"Missing cold fetch at {pa:#x}")
        ruby_cycles.append(int(done[1]))
        cpu_cycles.append(int(cycles))
    return median(ruby_cycles), median(cpu_cycles)


def analyse(folder, test, cpu, home, link):
    print("Checking", folder.name)
    log = (folder / "simulation.log").read_text()
    check("exiting with last active thread context 0" in log.splitlines(), "Incomplete simulation")
    logs = [(folder / f"cpu{i}.log").read_text() for i in (0, 1)]
    for role, text in enumerate(logs):
        passed = f"PASS mode={test} role={role} home={home}"
        check(text.splitlines().count(passed) == 1 and "FAIL" not in text, f"CPU {role} failed")

    first = BASE + 64 * home
    count = 64 if test == "latency" else 1
    addresses = {first + 128 * i for i in range(count)}
    events, crossed = read_trace(folder, addresses, link)
    for pa in addresses:
        banks = {node for node, dev, _, _ in events[pa] if dev == "L2Cache"}
        dirs = {node for node, dev, _, _ in events[pa] if dev == "Directory"}
        check(banks == dirs == {home}, f"Unexpected L2/Directory at {pa:#x}")
    if test == "latency":
        return check_latency(logs[cpu], events, crossed, cpu, home)
    check(crossed[first] == BOTH, "Missing cross-node traffic")
    check_coherence(logs, events[first])


def verify(out):
    links = [int(s) for s in (out / "links.txt").read_text().split()]
    check(links and links == sorted(set(links)) and min(links) > 0, "Invalid links.txt")
    for home in (0, 1):
        analyse(out / f"coherence_home{home}_link10", "coherence", 0, home, 10)

    detail, sweep = [], []
    for link in links:
        row = [link]
        for cpu in (0, 1):
            for home in (cpu, 1 - cpu):  # Local first, then remote.
                folder = out / f"latency_cpu{cpu}_home{home}_link{link}"
                ruby, measured = analyse(folder, "latency", cpu, home, link)
                kind = "local" if cpu == home else "remote"
                detail.append([cpu, home, kind, link, ruby, measured])
                row.append(ruby)
        sweep.append(row)

    with (out / "latency.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["cpu", "home", "kind", "inter_node_link_cycles",
                         "ruby_seq_median_cycles", "cpu_measured_median_cycles"])
        writer.writerows(detail)
    with (out / "latency_sweep.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["inter_node_link_cycles", "cpu0_local", "cpu0_remote",
                         "cpu1_local", "cpu1_remote"])
        writer.writerows(sweep)

    # Local medians occupy columns 1 and 3 (zero-based).
    for i in (1, 3):
        for row in sweep:
            check(row[i + 1] > row[i], f"Remote should exceed local at link {row[0]}")
        for a, b in zip(sweep, sweep[1:]):
            check(a[i] == b[i] and b[i + 1] > a[i + 1], f"Unexpected trend: {a} -> {b}")
    print(f"PASS ({4 * len(links) + 2} cases)", out / "latency_sweep.csv")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    try:
        verify(parser.parse_args().results)
    except (OSError, ValueError, KeyError, configparser.Error) as error:
        raise SystemExit(f"Check failed: {error}")
