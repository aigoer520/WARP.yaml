#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地优选 IP 脚本（零依赖，Python 3.8+ 标准库，跨平台）。

用途：在你自己的电脑/网络上实测 admin/ips.json 里 WARP 入口候选的线路质量，
把最快的一批入口 IP 写成新的 ips.json，供替换仓库 admin/ips.json 后重新锁定
ADMIN_RAW_BASE 的 commit（流程见 CHANGES-改造说明.md）。

测法与局限（诚实标注）：
  - MASQUE_H2 是 TCP（HTTP/2 over TLS），直接测 TCP 连接耗时，数值可信。
  - AmneziaWG / MASQUE_H3 是 UDP。无凭证时发不出合法 WireGuard 握手，
    对端通常不回包，所以 UDP 本身测不出延迟。本脚本对 UDP 入口改测
    同 IP 的 TCP 443 连接耗时，作为「到该入口的线路质量」代理指标排序；
    它不等于 UDP 隧道延迟，只用于在同一批候选里挑相对更近/更顺的入口。
  - 因此优选结果是「相对排序」而非绝对保证；换网络（家里/公司/手机热点）
    应在实际使用的网络上重跑。

本脚本不拉取任何第三方优选列表、不回传任何数据，只连候选入口本身。

VPN Gate 落地节点按国家/延迟过滤已做进 Worker（环境变量
VPNGATE_COUNTRIES / VPNGATE_MAX_PING_MS），不在本脚本重复实现。

用法示例：
  python3 tools/optimize_ip.py                 # 测速并打印排序（不写文件）
  python3 tools/optimize_ip.py --write         # 写回 admin/ips.json（先备份 .bak）
  python3 tools/optimize_ip.py --top 6 --rounds 3
  python3 tools/optimize_ip.py --list-only     # 只列候选，不测速
"""
import argparse
import concurrent.futures
import ipaddress
import json
import socket
import statistics
import sys
import time
from pathlib import Path

# 每个 /24 网段抽样测的主机号（确定性抽样，避免扫满 256 个地址）
SAMPLE_HOSTS = (1, 2, 3, 4, 5, 10, 20, 50, 100, 200)


def expand_candidates(entries, sample_hosts=SAMPLE_HOSTS):
    """把 ips 条目（IP / CIDR / 域名）展开为待测 IP 列表。域名解析为 A 记录。"""
    ips = []
    for entry in entries or []:
        entry = str(entry).strip()
        if not entry:
            continue
        host = entry.split(":")[0] if entry.count(":") == 1 else entry
        try:
            net = ipaddress.ip_network(host, strict=False)
            if net.num_addresses == 1:
                ips.append(str(net.network_address))
            elif net.version == 4:
                base = int(net.network_address)
                for h in sample_hosts:
                    if h < net.num_addresses:
                        ips.append(str(ipaddress.IPv4Address(base + h)))
            # IPv6 网段不抽样测（本地多无 IPv6 出口），原样保留在写回文件里
            continue
        except ValueError:
            pass
        try:
            for info in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM):
                ips.append(info[4][0])
        except OSError:
            print(f"  跳过无法解析的条目: {entry}", file=sys.stderr)
    # 去重保序
    seen, out = set(), []
    for ip in ips:
        if ip not in seen:
            seen.add(ip)
            out.append(ip)
    return out


def tcp_latency_ms(ip, port, timeout):
    """单次 TCP 连接耗时（毫秒），失败返回 None。"""
    start = time.perf_counter()
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return (time.perf_counter() - start) * 1000.0
    except OSError:
        return None


def measure(ip, port, rounds, timeout):
    """多轮测速取中位数；全部失败返回 None。"""
    samples = []
    for _ in range(rounds):
        v = tcp_latency_ms(ip, port, timeout)
        if v is not None:
            samples.append(v)
    if not samples:
        return None
    return statistics.median(samples)


def main():
    ap = argparse.ArgumentParser(description="WARP 入口 IP 本地优选（只测本地候选，不拉第三方列表）")
    ap.add_argument("--ips", default=str(Path(__file__).resolve().parent.parent / "admin" / "ips.json"),
                    help="候选 ips.json 路径（默认仓库 admin/ips.json）")
    ap.add_argument("--top", type=int, default=8, help="每个协议保留最快的前 N 个 IP（默认 8）")
    ap.add_argument("--rounds", type=int, default=2, help="每个 IP 测速轮数，取中位数（默认 2）")
    ap.add_argument("--timeout", type=float, default=2.0, help="单次连接超时秒数（默认 2）")
    ap.add_argument("--workers", type=int, default=32, help="并发数（默认 32）")
    ap.add_argument("--write", action="store_true", help="把优选结果写回 --ips 文件（原文件备份为 .bak）")
    ap.add_argument("--list-only", action="store_true", help="只列出展开的候选 IP，不测速")
    args = ap.parse_args()

    path = Path(args.ips)
    data = json.loads(path.read_text(encoding="utf-8"))
    result = {}
    for proto, block in data.items():
        if not isinstance(block, dict):
            result[proto] = block
            continue
        candidates = expand_candidates(block.get("ips"))
        print(f"\n[{proto}] 候选 {len(candidates)} 个入口 IP")
        if args.list_only:
            for ip in candidates:
                print(f"  {ip}")
            result[proto] = block
            continue
        # UDP 协议用同 IP 的 TCP 443 作线路质量代理指标（见文件头局限说明）
        probe_port = 443
        scored = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = {pool.submit(measure, ip, probe_port, args.rounds, args.timeout): ip
                    for ip in candidates}
            for fut in concurrent.futures.as_completed(futs):
                ip, ms = futs[fut], fut.result()
                if ms is not None:
                    scored.append((ms, ip))
        scored.sort()
        for ms, ip in scored[: max(args.top, 10)]:
            print(f"  {ip:<18} {ms:7.1f} ms")
        if not scored:
            print("  全部测速失败（网络不通或入口被拦），保留原配置不写回该协议", file=sys.stderr)
            result[proto] = block
            continue
        new_block = dict(block)
        new_block["ips"] = [ip for _, ip in scored[: args.top]]
        result[proto] = new_block

    if args.write and not args.list_only:
        bak = path.with_suffix(path.suffix + ".bak")
        bak.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        path.write_text(json.dumps(result, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
        print(f"\n已写回 {path}（原文件备份 {bak}）")
        print("下一步：提交仓库后，把 _worker.js 里 ADMIN_RAW_BASE 锁定的 commit 更新为新 commit 再部署。")
    elif not args.list_only:
        print("\n（未写文件；确认排序合理后加 --write 写回）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
