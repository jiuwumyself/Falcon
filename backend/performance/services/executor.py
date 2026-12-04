"""
RunExecutor — JMeter 子进程的生命周期编排（Step 3 主菜）。

每个 TaskRun 对应一个 RunExecutor 实例：
  pre_check → spawn JMeter → 心跳 + 取消监听 → 读 .jtl 算总结 → 归档
全程跑在 daemon=False 的子线程里，不阻塞 web 进程。

并发约束：
  - 同 task 串行：DB 唯一约束 unique_active_run_per_task 兜底，第二次启动直接 IntegrityError
  - 不同 task 不限并发：每个 run 一个独立线程 + 子进程

取消语义：
  - graceful 30s：子进程通过 stoptest 端口（默认 4445 起 + run hash）收 "StopTestNow"
  - 超时升级 SIGTERM → SIGKILL
"""
from __future__ import annotations

import csv
import os
import random
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone as dj_timezone

import requests

from . import influxdb as influxdb_svc
from . import jmx as jmx_svc
from . import pinpoint_collector as pinpoint_collector_svc
from . import scheduler as scheduler_svc
from . import jtl_merger
from .jmeter_runner import _augmented_env
from .jmeter import (
    archive_run_dir,
    cleanup_old_runs,
    ensure_jmeter_installed,
    ensure_plugins_installed,
    get_jmeter_bin,
    get_jmeter_home,
    get_run_dir,
    get_runs_dir,
)


# 模块级活跃 executor 注册表，cancel 走它定位线程
RUN_EXECUTORS: dict[str, 'RunExecutor'] = {}
_REGISTRY_LOCK = threading.Lock()

# JMeter stoptest 端口起点；不同 run 加 hash 偏移避免撞
_STOPTEST_PORT_BASE = 4445
_STOPTEST_PORT_RANGE = 1000

# graceful 取消超时 → SIGTERM → SIGKILL
# cancel 链路 worst case = HEARTBEAT(1s) + GRACEFUL + SIGTERM + SIGKILL(5s)
# JMeter 收到 StopTestNow 正常 1-2s 就退；5s 还不退基本卡死了，没必要陪它继续磨。
# 旧值 30/10 → 用户感觉点了取消等半天；改成 5/3 把 worst case 压到 ~14s。
_GRACEFUL_TIMEOUT_SEC = 5
_SIGTERM_TIMEOUT_SEC = 3

# P0 #4：任务最大运行时长限制（防止僵尸任务）。
# 默认 24 小时（86400s）。可通过 settings.MAX_RUN_DURATION_SEC 覆盖。
# 到达上限后自动标记为 TIMEOUT，触发 cancel 链路清理资源。
_MAX_RUN_DURATION_SEC = getattr(settings, 'MAX_RUN_DURATION_SEC', 86400)

# 心跳间隔 + duration 超时余量
_HEARTBEAT_INTERVAL_SEC = 1.0
_DURATION_OVERRUN_SEC = 60

# P0 #3 early abort gate：跑足 GRACE_PERIOD 秒后开始检查，每 INTERVAL 秒查一次最近
# WINDOW 秒错误率，若总样本 ≥ MIN_TOTAL 且 error_rate ≥ THRESHOLD → 自动中止。
_EARLY_ABORT_GRACE_SEC = 30
_EARLY_ABORT_CHECK_INTERVAL_SEC = 5
_EARLY_ABORT_WINDOW_SEC = 30
_EARLY_ABORT_THRESHOLD = 0.80
_EARLY_ABORT_MIN_TOTAL = 50

# § 12 S1 事件锚点 heartbeat 扫描间隔：每 N 秒扫一次 first_sample / first_error / first_5xx
_RUNTIME_ANCHOR_INTERVAL_SEC = 5

# 分布式：每 N 秒把每台 agent 的 errors.xml 增量拉回主控
# 这样运行中前端 ErrorByEndpointTable 就能拿到真实失败 body（不再 100% HTTP_REASON 兜底）
_ERRORS_XML_PULL_INTERVAL_SEC = 10

# 分布式：每 N 秒把每台 agent 的 results.jtl 拉回主控 + 合并到 <run_dir>/results.jtl
# 聚合端点（error-samples?aggregate=true / sampler-stats）扫的是主控本地 results.jtl，
# 不拉 → 运行中聚合表只能等所有 agent 终态后才能出数据（用户看到的「暂无错误样本」）
_PULL_JTL_INTERVAL_SEC = 10

# 保留最新 N 个 run 目录(更老的整删,分析数据已入 DB)。默认走 settings.RUN_KEEP_COUNT。
# 留 None 让 cleanup_old_runs 取 settings 默认(5),不在这里写死。
_RUN_KEEP_COUNT = None


def get_executor(run_id: str) -> 'RunExecutor | None':
    with _REGISTRY_LOCK:
        return RUN_EXECUTORS.get(run_id)


def register_executor(executor: 'RunExecutor') -> None:
    with _REGISTRY_LOCK:
        RUN_EXECUTORS[executor.run.run_id] = executor


def unregister_executor(run_id: str) -> None:
    with _REGISTRY_LOCK:
        RUN_EXECUTORS.pop(run_id, None)


class RunExecutor:
    def __init__(self, run):
        # 局部 import 避免循环依赖
        from ..models import TaskRun  # noqa: F401, PLC0415
        self.run = run
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._cancelled = threading.Event()
        # P0 #3 early abort：平台主动判定无效 run 时打标，_on_finish 据此标 FAILED
        # 而非 CANCELLED（区分"用户 cancel"vs"平台 abort 无效 run"）
        self._early_aborted = False
        # v1.2 多机调度状态
        self._selected_lgs: list = []                          # list[LoadGenerator]
        self._agent_runs: dict[int, dict] = {}                  # lg_id → {agent_run_id, base_url, jtl_path}
        self._agent_runs_lock = threading.Lock()
        # SSH 压力机状态（transport='ssh'：主控 SSH 进机器跑 jmeter，无实时 InfluxDB）
        self._ssh_lg = None                                     # 选中的 SSH LoadGenerator
        self._ssh_remote_dir: str | None = None                # 远端工作目录
        self._ssh_pid: str | None = None                       # 远端 jmeter PID（取消用）
        self._ssh_tunnel: subprocess.Popen | None = None       # 反向隧道进程（实时 Trends）
        # § 12 S1 实时锚点缓存：已写过的事件类型，heartbeat 跳过重复扫描
        self._anchors_recorded: set[str] = set()
        # falcon 层运行事件累积（spawn / cancel / 超时 / 终态决策等）。
        # cancel() 由 web 线程调用，需要锁保护并发追加。
        self._runtime_log_lines: list[str] = []
        self._runtime_log_lock = threading.Lock()

    # ── public ─────────────────────────────────────────────

    def start(self) -> None:
        """注册到全局表，起子线程。立即返回。"""
        register_executor(self)
        self._thread = threading.Thread(
            target=self._worker_thread,
            name=f'falcon-run-{self.run.run_id}',
            daemon=False,
        )
        self._thread.start()

    def cancel(self) -> None:
        """触发 graceful cancel；线程会在心跳里看到这个 flag 走清理路径。"""
        self._cancelled.set()
        self._append_runtime_log('WARN', '收到 cancel 信号（用户请求取消）')
        # 立即写 cancel_requested_at + status=cancelling
        from ..models import TaskRun, RunStatus  # noqa: PLC0415
        TaskRun.objects.filter(pk=self.run.pk).filter(
            status__in=[RunStatus.PRE_CHECKING, RunStatus.PENDING, RunStatus.RUNNING],
        ).update(
            status=RunStatus.CANCELLING,
            cancel_requested_at=dj_timezone.now(),
        )
        # 单机：子进程在跑则发 stoptest
        if self._proc and self._proc.poll() is None and self.run.stop_port:
            self._append_runtime_log('INFO', f'发送 StopTestNow 到本地 JMeter @ :{self.run.stop_port}')
            self._send_stoptest()
        # SSH：远端 kill jmeter PID（best-effort，轮询循环也会侦测 cancel）
        if self._ssh_lg and self._ssh_pid:
            try:
                self._ssh_exec(self._ssh_lg, f'kill -{self._ssh_pid} 2>/dev/null; '
                                             f'kill {self._ssh_pid} 2>/dev/null; true',
                               timeout=15)
                self._append_runtime_log('INFO', f'已远端 kill SSH JMeter pid={self._ssh_pid}')
            except Exception as e:  # noqa: BLE001
                self._append_runtime_log('WARN', f'远端 kill SSH JMeter 失败：{e}')
        # SSH：关反向隧道
        self._stop_reverse_tunnel()
        # 多机：广播 cancel 到所有 agent
        with self._agent_runs_lock:
            agent_runs = list(self._agent_runs.items())
        for lg_id, info in agent_runs:
            try:
                requests.post(
                    f'{info["base_url"]}/runs/{info["agent_run_id"]}/cancel',
                    timeout=5,
                    headers=self._agent_headers(),
                )
                self._append_runtime_log('INFO', f'已广播 cancel 到 agent {info.get("pod_name", lg_id)}')
            except requests.RequestException as e:
                self._append_runtime_log(
                    'WARN', f'广播 cancel 到 agent {info.get("pod_name", lg_id)} 失败：{e}',
                )

    # ── worker thread main ─────────────────────────────────

    def _worker_thread(self) -> None:
        """子线程入口：完整生命周期编排。"""
        # 子线程必须自己管理 DB 连接，否则会复用主线程的连接出错
        close_old_connections()
        try:
            from ..models import RunStatus  # noqa: PLC0415
            self._append_runtime_log(
                'INFO',
                f'run 启动：task={self.run.task.title!r} '
                f'vu={self.run.virtual_users} '
                f'ramp={self.run.ramp_up_seconds}s '
                f'duration={self.run.duration_seconds}s',
            )
            # 1) 预检
            ok, log = self._pre_check()
            self._update_run(pre_check_log=log)
            if not ok:
                self._append_runtime_log('ERROR', '预检未通过 → 终止 run')
                self._update_run(
                    status=RunStatus.PRE_CHECK_FAILED,
                    error_message='环境检测未通过，详情见 pre_check_log',
                    finished_at=dj_timezone.now(),
                )
                return
            self._append_runtime_log('INFO', '预检全部通过')
            if self._cancelled.is_set():
                self._append_runtime_log('WARN', '预检完成但已收到 cancel → 直接终止')
                self._update_run(
                    status=RunStatus.CANCELLED,
                    finished_at=dj_timezone.now(),
                )
                return

            # 2) 决策走 SSH / 分布式 agent / 本地
            self._selected_lgs = self._select_load_generators()
            ssh_lgs = [lg for lg in self._selected_lgs
                       if getattr(lg, 'transport', 'agent') == 'ssh']
            distributed = bool(self._selected_lgs) and not ssh_lgs

            self._update_run(status=RunStatus.PENDING)

            if ssh_lgs:
                self._ssh_lg = ssh_lgs[0]
                if len(ssh_lgs) > 1:
                    self._append_runtime_log(
                        'WARN',
                        f'选了 {len(ssh_lgs)} 台 SSH 压力机，当前 SSH 路径只用第一台'
                        f'（{self._ssh_lg.pod_name}）跑全量计划',
                    )
                self._append_runtime_log(
                    'INFO',
                    f'SSH 模式：{self._ssh_lg.ssh_user}@{self._ssh_lg.ip} '
                    f'（反向隧道实时 Trends + 终态 JTL 分析）',
                )
                self._update_run(
                    status=RunStatus.RUNNING,
                    started_at=dj_timezone.now(),
                    last_heartbeat_at=dj_timezone.now(),
                )
                self._pre_record_phase_anchors()
                exit_code = self._run_ssh()
            elif distributed:
                pods = ', '.join(lg.pod_name for lg in self._selected_lgs)
                self._append_runtime_log(
                    'INFO', f'分布式模式：{len(self._selected_lgs)} 台 agent → {pods}',
                )
                # 分布式路径（v1.2）：多 agent 并行
                self._update_run(
                    status=RunStatus.RUNNING,
                    started_at=dj_timezone.now(),
                    last_heartbeat_at=dj_timezone.now(),
                )
                self._pre_record_phase_anchors()
                exit_code = self._run_distributed()
            else:
                self._append_runtime_log('INFO', '本地模式：JMeter 子进程兜底（未选 agent）')
                # 本地兜底路径：原 v1.1 单机流程
                run_jmx = self._build_and_write_run_jmx()
                stop_port = self._allocate_stop_port()
                self._update_run(
                    status=RunStatus.RUNNING,
                    stop_port=stop_port,
                    started_at=dj_timezone.now(),
                    last_heartbeat_at=dj_timezone.now(),
                )
                self._pre_record_phase_anchors()
                self._proc = self._spawn_jmeter(run_jmx, stop_port)
                self._update_run(pid=self._proc.pid)
                self._append_runtime_log(
                    'INFO',
                    f'JMeter 子进程已启动 pid={self._proc.pid} '
                    f'stop_port={stop_port}',
                )
                exit_code = self._heartbeat_loop(self._proc)
                self._append_runtime_log('INFO', f'JMeter 子进程退出 exit_code={exit_code}')

            # 5) 总结 + 归档（两路径共用）
            self._on_finish(exit_code)
        except Exception:  # noqa: BLE001
            from ..models import RunStatus  # noqa: PLC0415
            err = traceback.format_exc()
            self._append_runtime_log('ERROR', f'worker 线程异常：{err.splitlines()[-1] if err else "unknown"}')
            self._update_run(
                status=RunStatus.FAILED,
                error_message=err[-2000:],
                finished_at=dj_timezone.now(),
            )
        finally:
            unregister_executor(self.run.run_id)
            close_old_connections()

    # ── pre check ──────────────────────────────────────────

    def _check_domains_resolvable(self, task, sub_lines: list) -> bool:
        """检查脚本里的域名是否可达（Environment 映射 或 DNS 可解析）。返回是否通过。

        跳过的情况（返回 True 不拦）：
          - 域名含 ${...} 变量：运行时才确定，静态查不了
          - 选了 SSH 型压力机：它在集群外，本进程的解析结果不代表它
        """
        import socket  # noqa: PLC0415
        from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

        from . import jmx as jmx_mod  # noqa: PLC0415

        lgs = list(self.run.load_generators.all())
        if any(getattr(lg, 'transport', 'agent') == 'ssh' for lg in lgs):
            sub_lines.append('ℹ️ 含 SSH 型压力机，域名解析检查跳过（其网络环境与主控不同）')
            return True

        xml = task.read_jmx_bytes()
        domains = jmx_mod.collect_sampler_domains(xml)
        if not domains:
            return True

        mapped = set()
        if task.environment_id and task.environment.host_entries:
            for entry in task.environment.host_entries:
                parsed = jmx_mod._parse_host_entry(entry)
                if parsed:
                    mapped.add(parsed[0])

        dynamic = {d for d in domains if '${' in d}
        static = sorted(domains - dynamic)

        def _resolvable(host: str) -> bool:
            try:
                socket.getaddrinfo(host, None)
                return True
            except OSError:
                return False

        to_probe = [d for d in static if d not in mapped]
        results = {}
        if to_probe:
            with ThreadPoolExecutor(max_workers=min(8, len(to_probe))) as ex:
                futs = {ex.submit(_resolvable, d): d for d in to_probe}
                for f, d in futs.items():
                    try:
                        results[d] = f.result(timeout=5)
                    except Exception:  # noqa: BLE001
                        results[d] = False

        bad = [d for d in to_probe if not results.get(d)]
        if bad:
            names = '、'.join(bad[:3]) + (f' 等 {len(bad)} 个' if len(bad) > 3 else '')
            sub_lines.append(f'❌ {len(bad)} 个域名压测机解析不了：{names}')
            env_hint = (f'当前环境「{task.environment.name}」的 hosts 里没有它们'
                        if task.environment_id else '当前任务未选择执行环境')
            sub_lines.append(f'      → {env_hint}；请在 Step 2 选择/配置包含这些域名'
                             f'映射的执行环境，否则跑起来会 100% UnknownHostException')
            return False
        else:
            ok_desc = []
            if mapped & domains:
                ok_desc.append(f'{len(mapped & domains)} 个走环境 hosts 映射')
            if to_probe:
                ok_desc.append(f'{len(to_probe)} 个 DNS 可解析')
            if dynamic:
                ok_desc.append(f'{len(dynamic)} 个是变量（运行时定）')
            sub_lines.append(f'✅ 域名解析: {"，".join(ok_desc) or "无 HTTP 域名"}')
        return True

    def _flush_pre_check_log(self, lines: list[str]) -> None:
        """把当前累积的预检日志同步写回 DB，让前端 3s 轮询能看到逐项点亮。"""
        self._update_run(pre_check_log='\n'.join(lines))

    def _append_runtime_log(self, level: str, msg: str) -> None:
        """追加一行 falcon 层运行事件日志并 flush 回 DB。

        格式：`HH:MM:SS.mmm | LEVEL | message`
        level: INFO / WARN / ERROR
        线程安全：用 lock 保护 _runtime_log_lines；cancel() 也走这里。
        """
        now = dj_timezone.localtime().strftime('%H:%M:%S.%f')[:-3]
        line = f'{now} | {level:5s} | {msg}'
        with self._runtime_log_lock:
            self._runtime_log_lines.append(line)
            snapshot = '\n'.join(self._runtime_log_lines)
        self._update_run(runtime_log=snapshot)

    def _pre_check(self) -> tuple[bool, str]:
        """返回 (ok, 多行日志)。任一项失败 ok=False。每跑完一项 flush 一次。

        每项格式：`<emoji> <标题> (<耗时>ms)` + 缩进的子项 `   ├─ ✅ ...`/`   └─ ...`
        """
        from .jmeter import JMETER_VERSION  # noqa: PLC0415
        lines: list[str] = []
        ok = True
        overall_t0 = time.monotonic()
        head_time = dj_timezone.localtime().strftime('%H:%M:%S.%f')[:-3]
        lines.append(f'[预检] 开始 {head_time}')
        self._flush_pre_check_log(lines)

        def _ms(t0: float) -> int:
            return int((time.monotonic() - t0) * 1000)

        # 1) JMeter 二进制
        t0 = time.monotonic()
        try:
            ensure_jmeter_installed()
            ensure_plugins_installed()
            jbin = get_jmeter_bin()
            if not jbin.exists():
                ok = False
                lines.append(f'❌ JMeter 二进制缺失 ({_ms(t0)}ms)')
                lines.append(f'   └─ 路径: {jbin}')
            else:
                lines.append(f'✅ JMeter {JMETER_VERSION} ({_ms(t0)}ms)')
                lines.append(f'   └─ {jbin}')
        except Exception as e:  # noqa: BLE001
            ok = False
            lines.append(f'❌ JMeter 安装失败 ({_ms(t0)}ms)')
            lines.append(f'   └─ {e}')
        self._flush_pre_check_log(lines)

        # 2) 脚本检查（拆 3 子项）
        t0 = time.monotonic()
        task = self.run.task
        sub_lines: list[str] = []
        sub_ok = True
        try:
            jmx_path = task.jmx_path()
            if not jmx_path.exists():
                sub_ok = False
                sub_lines.append(f'❌ JMX 原件不存在: {jmx_path}')
            else:
                size_kb = jmx_path.stat().st_size / 1024
                sub_lines.append(f'✅ JMX 原件: {jmx_path.name} ({size_kb:.1f} KB)')
            if not task.thread_groups_config:
                sub_ok = False
                sub_lines.append('❌ Step 2 任务配置为空，请先完成场景配置')
            else:
                tg_count = len(task.thread_groups_config)
                scenarios = ', '.join(
                    cfg.get('scenario', '?') for cfg in task.thread_groups_config
                )
                sub_lines.append(f'✅ Step 2 配置: {tg_count} 个 ThreadGroup [{scenarios}]')

            # CSV 绑定检查：JMX 里有 CSVDataSet 但没在平台绑定文件时，JMeter 启动时
            # 会抛 JMeterStopThreadException（"File xxx must exist and be readable"）
            # 把整个线程组的线程直接停掉——现象是该 TG 下所有 sampler 一条没跑，
            # 界面显示成一片「未被 JMeter 执行」，极难自查（实测踩过）。这里提前拦。
            # 触发场景最常见的是「重新上传脚本」——replace-jmx 会解绑全部 CSV。
            try:
                bound = {b.component_path for b in task.csv_bindings.all() if b.component_path}

                # list_components 返回的是组件**树**（children 嵌套），要拍平
                # 父级被禁用（如整个禁用的线程组）时，子组件自己的 enabled 仍是 true，
                # 但 JMeter 不会执行它，不该要求绑定——要整棵子树跳过。
                def _flat_csv(nodes):
                    for n in nodes:
                        if not n.enabled:
                            continue
                        if n.kind == 'CSVDataSet':
                            yield n
                        if n.children:
                            yield from _flat_csv(n.children)

                csv_nodes = list(_flat_csv(jmx_svc.list_components(jmx_path.read_bytes())))
                missing = [c for c in csv_nodes if c.path not in bound]
                if missing:
                    sub_ok = False
                    names = '、'.join(f'{c.testname or c.path}' for c in missing[:3])
                    more = f' 等 {len(missing)} 个' if len(missing) > 3 else ''
                    sub_lines.append(
                        f'❌ {len(missing)} 个 CSVDataSet 未绑定 CSV 文件：{names}{more}',
                    )
                    sub_lines.append(
                        f'      · 脚本中待绑定路径: {[c.path for c in missing]}；'
                        f'平台已绑定路径: {sorted(bound) or "无"}',
                    )
                    sub_lines.append(
                        '      → 在 Step 1 组件树里点该组件的回形针图标上传 CSV；'
                        '不绑定会导致该线程组所有接口一条都跑不出来',
                    )
                elif csv_nodes:
                    sub_lines.append(f'✅ CSV 绑定: {len(csv_nodes)} 个 CSVDataSet 均已绑定')
            except Exception as e:  # noqa: BLE001
                sub_lines.append(f'⚠️ CSV 绑定检查跳过: {e}')

            # 域名解析检查：脚本打的域名，压测机能不能解析？
            # 不检查的话，现象是预检全绿、跑起来 100% 报 UnknownHostException，
            # 要翻错误明细看 Java 堆栈才知道是 DNS（实测踩过：白跑 14179 个失败请求）。
            # 覆盖两种通过条件：① Environment hosts 里有映射（会注入 DNSCacheManager）
            # ② 本进程能解析（backend 和 agent 同集群同 CoreDNS，可代表 agent）。
            try:
                if not self._check_domains_resolvable(task, sub_lines):
                    sub_ok = False
            except Exception as e:  # noqa: BLE001
                sub_lines.append(f'⚠️ 域名解析检查跳过: {e}')

            # build_run_xml 试运行
            try:
                xml = jmx_svc.build_run_xml(
                    task,
                    inject_environment_dns=bool(task.environment_id),
                    inject_backend_listener=True,
                    run_id=self.run.run_id,
                )
                sub_lines.append(f'✅ 可执行 XML 组装通过 ({len(xml) / 1024:.1f} KB)')
            except Exception as e:  # noqa: BLE001
                sub_ok = False
                sub_lines.append(f'❌ 可执行 XML 组装失败: {e}')
        except Exception as e:  # noqa: BLE001
            sub_ok = False
            sub_lines.append(f'❌ 脚本检查异常: {e}')
        if not sub_ok:
            ok = False
        lines.append(
            f'{"✅" if sub_ok else "❌"} 脚本检查 ({_ms(t0)}ms)'
        )
        for i, sl in enumerate(sub_lines):
            prefix = '   └─' if i == len(sub_lines) - 1 else '   ├─'
            lines.append(f'{prefix} {sl}')
        self._flush_pre_check_log(lines)

        # 3) 磁盘空间
        t0 = time.monotonic()
        try:
            usage = shutil.disk_usage(get_runs_dir())
            free_mb = usage.free // (1024 * 1024)
            free_gb = usage.free / (1024 ** 3)
            if free_mb < 100:
                ok = False
                lines.append(f'❌ 磁盘空间不足 ({_ms(t0)}ms)')
                lines.append(f'   └─ 剩余 {free_mb} MB < 100 MB · {get_runs_dir()}')
            elif free_gb > 1024 * 100:
                # 某些 CSI 存储（生产 PVC 实测）会返回上百 PB 的荒唐值，
                # 「< 100MB 拒绝」这道保护形同虚设。如实标注，别让人以为空间充足。
                lines.append(f'⚠️ 磁盘空间读数异常 {free_gb:,.0f} GB ({_ms(t0)}ms)')
                lines.append(f'   └─ {get_runs_dir()}（存储驱动未上报真实容量，'
                             f'空间保护失效，请自行关注 PVC 用量）')
            else:
                lines.append(f'✅ 磁盘空间 剩余 {free_gb:.1f} GB ({_ms(t0)}ms)')
                lines.append(f'   └─ {get_runs_dir()}')
        except Exception as e:  # noqa: BLE001
            ok = False
            lines.append(f'❌ 磁盘检查失败 ({_ms(t0)}ms)')
            lines.append(f'   └─ {e}')
        self._flush_pre_check_log(lines)

        # 4) InfluxDB
        t0 = time.monotonic()
        try:
            if influxdb_svc.ping():
                # 幂等确保 falcon_default 30d 保留策略存在(忘跑 setup_influxdb 时
                # autogen 默认无限期会爆盘)。失败不阻断 pre_check。
                influxdb_svc.ensure_retention_policy()
                lines.append(f'✅ InfluxDB 可达 ({_ms(t0)}ms)')
                lines.append(
                    f'   └─ {settings.INFLUXDB_URL} '
                    f'(db={settings.INFLUXDB_DB}, '
                    f'retention={getattr(settings, "INFLUXDB_RETENTION", "?")})'
                )
            else:
                ok = False
                lines.append(f'❌ InfluxDB 不可达 ({_ms(t0)}ms)')
                lines.append(
                    f'   └─ {getattr(settings, "INFLUXDB_URL", "(未配置)")} '
                    f'· 请确认服务已启动且数据库存在（manage.py setup_influxdb）'
                )
        except Exception as e:  # noqa: BLE001
            ok = False
            lines.append(f'❌ InfluxDB 检查异常 ({_ms(t0)}ms)')
            lines.append(f'   └─ {e}')
        self._flush_pre_check_log(lines)

        # 5) Environment hosts TCP 探测
        # host_entries 兼容两种格式（同 _inject_dns_cache_manager）：
        #   - dict {"hostname": "...", "ip": "..."}
        #   - str "10.0.0.1 hostname.foo.com"（/etc/hosts 风格 + # 注释）
        # 用 jmx_svc._parse_host_entry 统一规范化。
        # 随机抽 10 条，只汇总通过 / 未通过数；不阻塞 ok（内网未开 80/443 也常见）。
        t0 = time.monotonic()
        if task.environment_id and task.environment.host_entries:
            parsed: list[tuple[str, str]] = []
            for entry in task.environment.host_entries:
                pair = jmx_svc._parse_host_entry(entry)
                if pair:
                    parsed.append(pair)
            if not parsed:
                lines.append(f'ℹ️  Environment hosts 全部无法解析 ({_ms(t0)}ms)')
                lines.append(f'   └─ Environment: {task.environment.name}，跳过 TCP 探测')
            else:
                sample_size = min(10, len(parsed))
                sample = random.sample(parsed, sample_size)
                passed = 0
                failed_pairs: list[str] = []
                for _host, ip in sample:
                    reachable = False
                    for port in (80, 443):
                        try:
                            with socket.create_connection((ip, port), timeout=2):
                                reachable = True
                                break
                        except OSError:
                            continue
                    if reachable:
                        passed += 1
                    else:
                        failed_pairs.append(f'{_host}({ip})')
                failed = len(failed_pairs)
                if failed == 0:
                    lines.append(
                        f'✅ Environment hosts {passed}/{sample_size} TCP 可达 '
                        f'({_ms(t0)}ms)'
                    )
                    lines.append(f'   └─ Environment: {task.environment.name}（共 {len(parsed)} 条）')
                else:
                    lines.append(
                        f'⚠️  Environment hosts {passed}/{sample_size} TCP 可达 '
                        f'({_ms(t0)}ms · 非致命)'
                    )
                    lines.append(f'   ├─ Environment: {task.environment.name}（共 {len(parsed)} 条）')
                    lines.append(f'   └─ 不可达 {failed}：{", ".join(failed_pairs[:5])}{"…" if failed > 5 else ""}')
            self._flush_pre_check_log(lines)
        else:
            lines.append(f'ℹ️  Environment 未配置，跳过 hosts 探测 ({_ms(t0)}ms)')
            self._flush_pre_check_log(lines)

        # 6) 压力源（agent）
        # 判定与 _select_load_generators 对齐：status=idle 且心跳 ≤ 3 min。
        # 未选 agent / 全不可用时，按 settings.LOCAL_FALLBACK 决定是否拒绝。
        t0 = time.monotonic()
        from datetime import timedelta  # noqa: PLC0415
        from django.utils import timezone as _tz  # noqa: PLC0415
        from ..models import LoadGeneratorStatus  # noqa: PLC0415

        local_fallback = bool(getattr(settings, 'LOCAL_FALLBACK', True))
        selected = list(self.run.load_generators.all())

        if not selected:
            if local_fallback:
                lines.append(f'✅ 压力源 走本地 JMeter 兜底 ({_ms(t0)}ms)')
                lines.append('   └─ 未选 agent，LOCAL_FALLBACK=1')
            else:
                ok = False
                lines.append(f'❌ 压力源未配置 ({_ms(t0)}ms)')
                lines.append('   └─ 未选 agent，且本地兜底已关闭（LOCAL_FALLBACK=0）')
        else:
            cutoff = _tz.now() - timedelta(minutes=3)
            usable = []
            agent_lines: list[str] = []
            for lg in selected:
                fresh = lg.last_heartbeat_at and lg.last_heartbeat_at >= cutoff
                hb_ago = (
                    int((_tz.now() - lg.last_heartbeat_at).total_seconds())
                    if lg.last_heartbeat_at else None
                )
                hb_str = f'{hb_ago}s 前' if hb_ago is not None else '从未'
                if lg.status == LoadGeneratorStatus.IDLE and fresh:
                    usable.append(lg)
                    agent_lines.append(
                        f'✅ {lg.pod_name}: idle, max={lg.max_vusers} VU, 心跳 {hb_str}'
                    )
                else:
                    reason = '心跳过期' if not fresh else lg.status
                    agent_lines.append(
                        f'❌ {lg.pod_name}: {reason}, max={lg.max_vusers} VU, 心跳 {hb_str}'
                    )

            capacity = sum(lg.max_vusers for lg in usable)
            if usable and capacity >= self.run.virtual_users:
                head = (
                    f'✅ 压力源 {len(usable)}/{len(selected)} 台可用，容量合计 '
                    f'{capacity} VU ({_ms(t0)}ms)'
                )
            elif usable and capacity < self.run.virtual_users:
                ok = False
                head = (
                    f'❌ 压力源容量不足 {capacity}/{self.run.virtual_users} VU '
                    f'({_ms(t0)}ms)'
                )
            elif local_fallback:
                head = (
                    f'⚠️  压力源 0/{len(selected)} 台可用 → 走本地兜底 '
                    f'({_ms(t0)}ms)'
                )
            else:
                ok = False
                head = (
                    f'❌ 压力源 0/{len(selected)} 台可用 '
                    f'(本地兜底已关闭 LOCAL_FALLBACK=0) ({_ms(t0)}ms)'
                )
            lines.append(head)
            for i, al in enumerate(agent_lines):
                prefix = '   └─' if i == len(agent_lines) - 1 else '   ├─'
                lines.append(f'{prefix} {al}')
        self._flush_pre_check_log(lines)

        # 总结
        total_ms = int((time.monotonic() - overall_t0) * 1000)
        if ok:
            lines.append(f'[预检] 全部通过 (耗时 {total_ms}ms)')
        else:
            lines.append(f'[预检] 未通过 (耗时 {total_ms}ms)')
        self._flush_pre_check_log(lines)
        self._flush_pre_check_log(lines)

        return ok, '\n'.join(lines)

    # ── v1.2 多机调度 ───────────────────────────────────────

    def _select_load_generators(self) -> list:
        """从 TaskRun.load_generators M2M 拿用户 Step 3 选的 agent 集合。
        要求：status=idle **且** 心跳新鲜（≤ 3 min）。心跳过老的 idle 是
        release_idle_agents 还没跑过的"假活"行，POST 给它会 connection refused。
        全部失效 → 返回空 → 走本地兜底（如果 LOCAL_FALLBACK 关了，pre_check 已经拒绝）。"""
        from datetime import timedelta  # noqa: PLC0415
        from django.utils import timezone as _tz  # noqa: PLC0415
        from ..models import LoadGeneratorStatus  # noqa: PLC0415
        cutoff = _tz.now() - timedelta(minutes=3)
        idle = list(self.run.load_generators.filter(status=LoadGeneratorStatus.IDLE))
        lgs = []
        for lg in idle:
            # ssh 型没有心跳机制（不跑 falcon-agent），只要 idle 就用，不卡心跳新鲜度
            if getattr(lg, 'transport', 'agent') == 'ssh':
                lgs.append(lg)
            elif lg.last_heartbeat_at and lg.last_heartbeat_at >= cutoff:
                lgs.append(lg)
        # 立即占用：别等 agent 30s 后自己上报 busy，否则并发起第二个任务会抢到同一批机器
        self._mark_generators(lgs, busy=True)
        return lgs

    def _mark_generators(self, lgs: list, busy: bool) -> None:
        """派发/收尾时占用或释放压力机。

        为什么需要：agent 的 busy 状态是它自己每 30s 心跳上报的（agent/main.py
        _current_status），主控派发时不标记的话，**起完任务 A 的 30 秒内**那批机器
        在主控看来还是 idle —— 这时起任务 B 会选中同一批机器，一台 agent 上并行跑
        两个 JMeter，CPU/内存互抢，两边数据都失真且界面上看不出来。

        释放时只把「本 run 占用的、当前仍是 busy」的置回 idle，避免误伤：
        agent 上报的真实 busy（它还在跑别的 run）会被下一次心跳纠正回来。
        SSH 型没有心跳机制，同样按这里的标记走。
        """
        from ..models import LoadGenerator, LoadGeneratorStatus  # noqa: PLC0415
        ids = [lg.id for lg in lgs if getattr(lg, 'id', None)]
        if not ids:
            return
        target = LoadGeneratorStatus.BUSY if busy else LoadGeneratorStatus.IDLE
        cond = LoadGeneratorStatus.IDLE if busy else LoadGeneratorStatus.BUSY
        try:
            LoadGenerator.objects.filter(id__in=ids, status=cond).update(status=target)
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: 压力机状态标记失败({target}): {e}', file=sys.stderr)

    def _agent_headers(self) -> dict:
        token = getattr(settings, 'FALCON_AGENT_TOKEN', '') or ''
        h = {}
        if token:
            h['Authorization'] = f'Bearer {token}'
        return h

    def _pull_agent_jtls_and_merge(self, run_dir: Path) -> None:
        """周期性把每台 agent 的 jtl 拉回主控 + merge 到 <run_dir>/results.jtl。

        - 拉每台 agent /runs/:id/jtl，覆盖写 <run_dir>/<pod_name>.jtl
        - 调 jtl_merger.merge_jtls 写到 <run_dir>/.results.jtl.tmp 再原子 replace
          为 results.jtl（防聚合端点读到半写文件）
        - 拉空 / 404 / 网络错都静默；只要至少一台 agent 有数据就能合并出非空 jtl
        - 终态后 _run_distributed 仍会跑一次最终 merge（见下方代码），覆盖此处运行
          中拿到的"截断"快照
        """
        with self._agent_runs_lock:
            agent_runs = list(self._agent_runs.values())

        jtl_paths: list[Path] = []
        for info in agent_runs:
            try:
                r = requests.get(
                    f'{info["base_url"]}/runs/{info["agent_run_id"]}/jtl',
                    timeout=30, headers=self._agent_headers(), stream=True,
                )
                if r.status_code != 200:
                    continue
                target = info['jtl_path']
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_suffix('.jtl.tmp')
                with tmp.open('wb') as f:
                    for chunk in r.iter_content(8192):
                        f.write(chunk)
                tmp.replace(target)
                jtl_paths.append(target)
            except (requests.RequestException, OSError):
                continue

        if not jtl_paths:
            return

        merged_final = run_dir / 'results.jtl'
        merged_tmp = run_dir / '.results.jtl.tmp'
        try:
            jtl_merger.merge_jtls(jtl_paths, merged_tmp)
            merged_tmp.replace(merged_final)
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: runtime jtl merge failed: {e}', file=sys.stderr)
            try:
                merged_tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def _pull_agent_errors_xml(self, run_dir: Path) -> None:
        """把每台 agent 的 errors.xml 拉回主控 <run_dir>/errors_<pod>.xml。

        - 覆盖写（不增量）：每个 agent 的 errors.xml 流式 append，每次 GET 拿当时
          全量；views.error_samples 的 iterparse(recover=True) 能读未闭合 XML。
        - 写盘走 .tmp + os.replace 原子切换，避免主控并发读到半写文件。
        - 404 / 网络错 / IO 错都静默——拉不到时前端自然 fallback 到 HTTP_REASON。
        """
        with self._agent_runs_lock:
            agent_runs = list(self._agent_runs.values())
        for info in agent_runs:
            try:
                r = requests.get(
                    f'{info["base_url"]}/runs/{info["agent_run_id"]}/errors-xml',
                    timeout=15, headers=self._agent_headers(), stream=True,
                )
                if r.status_code != 200:
                    continue
                pod = info.get('pod_name') or 'agent'
                err_path = run_dir / f'errors_{pod}.xml'
                tmp_path = err_path.with_suffix('.xml.tmp')
                with tmp_path.open('wb') as f:
                    for chunk in r.iter_content(8192):
                        f.write(chunk)
                tmp_path.replace(err_path)
            except (requests.RequestException, OSError):
                continue

    # ── SSH 压力机路径 ─────────────────────────────────────
    # SSH 连接拼接抽到 services/ssh.py（与 load-generators ssh-refresh 端点共用）。
    # 这里用薄包装保留 self._ssh_exec / _ssh_push 调用点不变。

    def _ssh_exec(self, lg, remote_cmd: str, *, timeout: int = 60,
                  input_bytes: bytes | None = None) -> subprocess.CompletedProcess:
        from . import ssh as ssh_svc  # noqa: PLC0415
        return ssh_svc.ssh_run(lg, remote_cmd, timeout=timeout, input_bytes=input_bytes)

    def _ssh_push(self, lg, remote_path: str, data: bytes, *, timeout: int = 120) -> None:
        from . import ssh as ssh_svc  # noqa: PLC0415
        ssh_svc.ssh_push(lg, remote_path, data, timeout=timeout)

    def _stop_reverse_tunnel(self) -> None:
        """关掉反向隧道进程（幂等）。cancel / 终态 / 异常都安全调用。"""
        t = self._ssh_tunnel
        self._ssh_tunnel = None
        if t and t.poll() is None:
            try:
                t.terminate()
                t.wait(timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    t.kill()
                except Exception:  # noqa: BLE001
                    pass

    def _start_reverse_tunnel(self, lg) -> int | None:
        """起 ssh -N -R 反向隧道：box 的 localhost:<tport> → 主控 InfluxDB。
        成功返回 tport（box 端端口），失败/主控 InfluxDB 不可达返回 None（降级仅终态）。"""
        from urllib.parse import urlparse  # noqa: PLC0415
        from . import ssh as ssh_svc  # noqa: PLC0415
        if not influxdb_svc.ping():
            self._append_runtime_log(
                'WARN', '主控 InfluxDB 不可达 → SSH run 无实时 Trends，仅终态 JTL 分析')
            return None
        influx = urlparse(getattr(settings, 'INFLUXDB_URL', 'http://localhost:8086'))
        influx_port = influx.port or 8086
        # 转发目标 host：dev 时 InfluxDB 在主控 localhost；K8s 时是独立 service（后端 pod 的
        # localhost 没有它）→ 用 INFLUXDB_URL 的 host（如 falcon-influxdb）让隧道转发到对处。
        influx_host = influx.hostname or 'localhost'
        # box 端隧道端口：18086 + run_id hash 偏移，避免同 box 并发 run 撞端口
        tport = 18086 + int(self.run.run_id, 16) % 2000
        try:
            self._ssh_tunnel = subprocess.Popen(
                ssh_svc.reverse_tunnel_cmd(lg, local_port=influx_port, remote_port=tport,
                                           forward_host=influx_host),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            time.sleep(2)  # 等隧道建好（ExitOnForwardFailure → 端口占用会立刻退）
            if self._ssh_tunnel.poll() is not None:
                self._append_runtime_log(
                    'WARN', '反向隧道启动失败（box 端口占用?）→ 降级仅终态分析，无实时 Trends')
                self._ssh_tunnel = None
                return None
            self._append_runtime_log(
                'INFO', f'反向隧道已建立 box:{tport} → 主控 InfluxDB {influx_host}:{influx_port}（实时 Trends 可用）')
            return tport
        except Exception as e:  # noqa: BLE001
            self._append_runtime_log('WARN', f'反向隧道启动异常：{e} → 仅终态分析')
            self._stop_reverse_tunnel()
            return None

    def _run_ssh(self) -> int:
        """SSH 压力机：主控 SSH 进机器直接跑 jmeter。

        流程：起 ssh -N -R 反向隧道（box→主控 InfluxDB，实时 Trends）→ build_run_xml
        注入 BackendListener 指向隧道端口 → base64 推 JMX + CSV → 远端 nohup 起 jmeter -n
        → 轮询 PID 存活（侦测 cancel/超时）→ 进程退出后 cat 拉回 results.jtl / jmeter.log
        / errors.xml → 写到 run_dir → 返回远端 jmeter 退出码给 _on_finish。
        隧道不可用（主控 InfluxDB 没开 / 端口占用）时降级为仅终态 JTL 分析（无实时 Trends）。
        """
        from .jmeter import get_scripts_dir, _atomic_write_bytes  # noqa: PLC0415
        lg = self._ssh_lg
        run_dir = get_run_dir(self.run.run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        remote_dir = f'/tmp/falcon-runs/{self.run.run_id}'
        self._ssh_remote_dir = remote_dir
        jhome = (lg.jmeter_home or '/usr/local/apache-jmeter-5.6.3').rstrip('/')

        # 0) 起反向隧道：box 的 localhost:<tport> 反向转发到主控 InfluxDB。tport=None 表示
        #    隧道没起来 → live=False，降级仅终态分析。
        tport = self._start_reverse_tunnel(lg)
        live = tport is not None

        # 1) 生成可执行 XML。live 时注入 BackendListener 指向隧道端口（host tag 让 by_host
        #    切线一致）；注入 error_response_listener 让远端写 errors.xml（拉回后抽错误 body）。
        try:
            xml = jmx_svc.build_run_xml(
                self.run.task,
                inject_environment_dns=bool(self.run.task.environment_id),
                inject_backend_listener=live,
                influxdb_url_override=(f'http://localhost:{tport}' if live else None),
                extra_backend_tags={'host': lg.pod_name},
                inject_error_response_listener=True,
                run_id=self.run.run_id,
            )
        except Exception as e:  # noqa: BLE001
            self._append_runtime_log('ERROR', f'生成 run XML 失败：{e}')
            self._update_run(error_message=f'生成 run XML 失败: {e}')
            self._stop_reverse_tunnel()
            return 1

        # build_run_xml 把 CSVDataSet filename 改成了本机 scripts 绝对路径，远端不存在。
        # 把本机 scripts 目录前缀替换成远端目录，再把 CSV 推到 remote_dir/<basename>。
        scripts_prefix = (str(get_scripts_dir()) + os.sep).encode()
        xml = xml.replace(scripts_prefix, (remote_dir + '/').encode())

        # 2) 推 JMX + CSV
        try:
            self._ssh_exec(lg, f'mkdir -p {remote_dir}', timeout=30)
            self._ssh_push(lg, f'{remote_dir}/run.jmx', xml)
            scripts_dir = get_scripts_dir()
            for binding in self.run.task.csv_bindings.all():
                if not binding.filename:
                    continue
                src = scripts_dir / binding.filename
                if not src.exists():
                    continue
                self._ssh_push(lg, f'{remote_dir}/{binding.filename}', src.read_bytes())
            self._append_runtime_log('INFO', f'已推送 run.jmx + CSV 到 {lg.ip}:{remote_dir}')
        except Exception as e:  # noqa: BLE001
            self._append_runtime_log('ERROR', f'推送压测文件到远端失败：{e}')
            self._update_run(error_message=f'推送压测文件到远端失败: {e}')
            self._stop_reverse_tunnel()
            return 1

        # 3) 远端 nohup 起 jmeter，记录退出码到 rc，回显 PID
        save_props = (
            '-Jjmeter.save.saveservice.response_message=true '
            '-Jjmeter.save.saveservice.assertion_results_failure_message=true '
            '-Jjmeter.save.saveservice.url=true'
        )
        # setsid + 子 shell + exit：真正脱离 SSH 通道立即返回 PID（不加 setsid 的话
        # ssh 会一直等到后台 jmeter 跑完才返回 → 轮询/实时隧道全废）。setsid 让 sh -c
        # 成为新会话+进程组组长，PID 即组 ID → 取消时 `kill -PID` 连 java 子进程一锅端。
        jmeter_cmd = (
            f'cd {remote_dir} && '
            f'(setsid sh -c "{jhome}/bin/jmeter -n -t run.jmx -l results.jtl -j jmeter.log '
            f'{save_props}; echo \\$? > rc" > jmeter.out 2>&1 </dev/null & echo $!) ; exit'
        )
        try:
            r = self._ssh_exec(lg, jmeter_cmd, timeout=30)
            pid = r.stdout.decode('utf-8', 'ignore').strip().splitlines()[-1].strip()
            if r.returncode != 0 or not pid.isdigit():
                raise RuntimeError(r.stderr.decode('utf-8', 'ignore')[:300] or f'未拿到 PID（{pid!r}）')
            self._ssh_pid = pid
            self._update_run(pid=int(pid))
            self._append_runtime_log('INFO', f'远端 JMeter 已启动 pid={pid}')
        except Exception as e:  # noqa: BLE001
            self._append_runtime_log('ERROR', f'远端启动 JMeter 失败：{e}')
            self._update_run(error_message=f'远端启动 JMeter 失败: {e}')
            self._stop_reverse_tunnel()
            return 1

        # 4) 轮询 PID 存活（3s 间隔），侦测 cancel / 超时
        tg_cfg = self.run.task.thread_groups_config or []
        fallback = self.run.duration_seconds or 0
        max_wall = (
            scheduler_svc.estimate_max_wall_sec(tg_cfg, fallback) + _DURATION_OVERRUN_SEC
            if (tg_cfg or fallback) else 0
        )
        start_t = time.monotonic()
        killed_for_timeout = False
        while True:
            time.sleep(3)
            self._update_run(last_heartbeat_at=dj_timezone.now())
            # 进程是否还活着：kill -0 退出 0 = 活
            try:
                alive = self._ssh_exec(
                    lg, f'kill -0 {self._ssh_pid} 2>/dev/null && echo Y || echo N',
                    timeout=20,
                ).stdout.decode('utf-8', 'ignore').strip().endswith('Y')
            except Exception:  # noqa: BLE001
                # 单次探测失败不立刻判死，继续下一轮
                continue
            if not alive:
                break
            if self._cancelled.is_set():
                self._append_runtime_log('INFO', '收到 cancel → 远端 kill JMeter')
                try:
                    # kill -PID = 杀整个进程组（连 java 子进程），PID 是 setsid 组长
                    self._ssh_exec(lg, f'kill -{self._ssh_pid} 2>/dev/null; true', timeout=15)
                except Exception:  # noqa: BLE001
                    pass
                break
            if max_wall and (time.monotonic() - start_t) > max_wall:
                killed_for_timeout = True
                self._append_runtime_log('WARN', f'超过最大时长 {max_wall}s → 远端 kill JMeter')
                try:
                    self._ssh_exec(lg, f'kill -{self._ssh_pid} 2>/dev/null; true', timeout=15)
                except Exception:  # noqa: BLE001
                    pass
                from ..models import TaskRun, RunStatus  # noqa: PLC0415
                TaskRun.objects.filter(pk=self.run.pk).update(status=RunStatus.TIMEOUT)
                break

        # jmeter 已退出 → 关反向隧道（BackendListener 不再写，隧道使命完成）
        self._stop_reverse_tunnel()

        # 5) 拉回 results.jtl / jmeter.log / errors.xml + 远端退出码
        rc = 0
        for name in ('results.jtl', 'jmeter.log', 'errors.xml'):
            try:
                r = self._ssh_exec(lg, f'cat {remote_dir}/{name} 2>/dev/null', timeout=180)
                if r.returncode == 0 and r.stdout:
                    _atomic_write_bytes(run_dir / name, r.stdout)
            except Exception as e:  # noqa: BLE001
                self._append_runtime_log('WARN', f'拉回 {name} 失败：{e}')
        try:
            rc_out = self._ssh_exec(lg, f'cat {remote_dir}/rc 2>/dev/null', timeout=20)
            rc_str = rc_out.stdout.decode('utf-8', 'ignore').strip()
            rc = int(rc_str) if rc_str.isdigit() else (1 if killed_for_timeout else 0)
        except Exception:  # noqa: BLE001
            rc = 1 if killed_for_timeout else 0

        # 6) 清远端
        try:
            self._ssh_exec(lg, f'rm -rf {remote_dir}', timeout=30)
        except Exception:  # noqa: BLE001
            pass

        jtl = run_dir / 'results.jtl'
        if not jtl.exists() or jtl.stat().st_size == 0:
            if not killed_for_timeout and not self._cancelled.is_set():
                self._append_runtime_log('ERROR', '远端未产生 results.jtl（见 jmeter.log）')
            return rc or 1
        self._append_runtime_log('INFO', f'SSH 压测结束 远端 exit={rc}，已拉回 JTL')
        return rc

    def _run_distributed(self) -> int:
        """
        多 agent 编排：
          1. compute_shards 算每台 vusers
          2. 给每台 build_shard_jmx → POST /runs (multipart)
          3. 心跳轮询每台 agent /runs/:id 状态
          4. 全部退出后 GET /jtl 拉回各文件 → jtl_merger.merge_jtls 写到 run_dir/results.jtl
        返 exit_code 兼容 _on_finish 的语义（0=success / 非 0=failed）
        """
        from ..models import RunStatus  # noqa: PLC0415
        run_dir = get_run_dir(self.run.run_id)
        run_dir.mkdir(parents=True, exist_ok=True)

        # 分片必须吃 build_run_xml 同源的配置（task.thread_groups_config）：jmx 是按
        # live 配置生成的，_apply_shard_split 也按它拆，否则拆出来的份额和 jmx 里的 TG
        # 对不上。compute_shards 精确拆分（不再翻倍）+ 自动减 agent（step_users 等粒度
        # 不足以铺满所选 agent 时弃用多余的台）。
        tg_cfgs = self.run.task.thread_groups_config or []
        shards, dropped = scheduler_svc.compute_shards(
            tg_cfgs, self._selected_lgs, fallback_vusers=self.run.virtual_users or 1,
        )
        if not shards:
            self._append_runtime_log('ERROR', '分片计算结果为空 → 无可用 agent')
            self._update_run(error_message='分片计算结果为空：无可用 agent')
            return 1
        if dropped > 0:
            self._append_runtime_log(
                'INFO',
                f'任务并发粒度不足以铺满所选 agent：已自动减用 {len(shards)} 台'
                f'（弃用 {dropped} 台空转 agent）',
            )
        # 每台 agent 起一个分片任务
        for shard in shards:
            try:
                shard_jmx = scheduler_svc.build_shard_jmx(
                    self.run.task,
                    run_id=self.run.run_id,
                    shard=shard,
                    total_shards=len(shards),
                    # 分布式：jmx 在 agent 容器里跑，烤进容器可达的 InfluxDB URL
                    # （主控自己读 InfluxDB 仍走 settings.INFLUXDB_URL）
                    influxdb_url=getattr(
                        settings, 'AGENT_INFLUXDB_URL', getattr(settings, 'INFLUXDB_URL', ''),
                    ),
                    influxdb_db=getattr(settings, 'INFLUXDB_DB', 'jmeter'),
                )
            except (ValueError, jmx_svc.JmxParseError) as e:
                # 拆分失败按同一份配置算，第一片就会失败 → 此时还没有任何 agent 开跑
                self._append_runtime_log('ERROR', f'shard 构建失败 → agent {shard.pod_name}：{e}')
                self._update_run(error_message=f'分片 JMX 构建失败：{e}')
                return 1
            files = [('jmx_file', ('run.jmx', shard_jmx, 'application/xml'))]
            # 阶段 3：把 task.csv_bindings 的 CSV 文件作 multipart 上传给 agent。
            # build_shard_jmx 已经把 CSVDataSet filename 改成 'csv/<filename>'（agent 端
            # 相对路径），agent main.py 收到 csv_files 后写到 <work_dir>/csv/<filename>，
            # JMeter 按 jmx 所在目录解析相对路径，对得上。
            #
            # 切片开关 settings.CSV_SLICE_ENABLED：
            #   - False（默认）→ 全量副本（字典表 / 共享参数场景）
            #   - True → slice_csv_by_offset 按行模 (row_idx % shard_count == shard_index)
            #     切片，各 agent 只拿自己那部分（账号池等"数据只能用一次"场景）
            csv_slice = getattr(settings, 'CSV_SLICE_ENABLED', False)
            from .jmeter import get_scripts_dir  # noqa: PLC0415
            scripts_dir = get_scripts_dir()
            for binding in self.run.task.csv_bindings.all():
                if not binding.component_path or not binding.filename:
                    continue
                src = scripts_dir / binding.filename
                if not src.exists():
                    print(f'[executor] WARN: csv binding {binding.filename} 物理文件不存在，跳过',
                          file=sys.stderr)
                    continue
                if csv_slice and len(shards) > 1:
                    try:
                        payload = scheduler_svc.slice_csv_by_offset(
                            src, shard_index=shard.index, shard_count=len(shards),
                        )
                    except Exception as e:  # noqa: BLE001
                        # 切片失败（编码 / 格式异常）→ 兜底全量副本，不阻断 run
                        print(f'[executor] WARN: csv slice {binding.filename} 失败兜底全量: {e}',
                              file=sys.stderr)
                        payload = src.read_bytes()
                else:
                    payload = src.read_bytes()
                files.append((
                    'csv_files',
                    (binding.filename, payload, 'text/csv'),
                ))
            # multipart 附件（.wav/.jpg 等）：与 CSV 走同一个 csv_files 通道，
            # agent 落到 <work_dir>/csv/<filename>，与 build_shard_jmx 改写的
            # 相对路径对得上。附件不切片——每台都要完整文件。
            try:
                for asset in self.run.task.asset_files.all():
                    src = scripts_dir / asset.filename
                    if not src.exists():
                        print(f'[executor] WARN: 附件 {asset.filename} 物理文件不存在，跳过',
                              file=sys.stderr)
                        continue
                    files.append((
                        'csv_files',
                        (asset.filename, src.read_bytes(), 'application/octet-stream'),
                    ))
            except Exception as e:  # noqa: BLE001
                print(f'[executor] WARN: 附件分发失败 {e}', file=sys.stderr)

            try:
                r = requests.post(
                    f'{shard.base_url}/runs',
                    data={'master_run_id': self.run.run_id},
                    files=files,
                    timeout=30,
                    headers=self._agent_headers(),
                )
                r.raise_for_status()
                data = r.json()
                self._append_runtime_log(
                    'INFO',
                    f'shard 派发成功 → agent {shard.pod_name} '
                    f'(vu={shard.vusers}, agent_run_id={data.get("run_id")})',
                )
            except (requests.RequestException, ValueError) as e:
                self._append_runtime_log(
                    'ERROR', f'shard 派发失败 → agent {shard.pod_name}：{e}',
                )
                self._update_run(error_message=f'agent {shard.pod_name} POST /runs 失败: {e}')
                return 1
            with self._agent_runs_lock:
                self._agent_runs[shard.load_generator_id] = {
                    'agent_run_id': data['run_id'],
                    'pid': data.get('pid'),
                    'base_url': shard.base_url,
                    'pod_name': shard.pod_name,
                    'jtl_path': run_dir / f'{shard.pod_name}.jtl',
                    'finished': False,
                    'exit_code': None,
                }

        # 心跳轮询：1s 间隔；max_wall 同单机版（ramp + duration + DURATION_OVERRUN）
        # P0 #1：max_wall 按 TG kind 算（旧公式 ramp+duration+60 不适配 Stepping/
        # Concurrency/Ultimate/Arrivals 这些 plugin TG，导致实际 145s 算成 125s 误标
        # timeout）。estimate_max_wall_sec 会取所有启用 TG 的 max（并行），最少 1 秒。
        tg_cfg = self.run.task.thread_groups_config or []
        fallback = self.run.duration_seconds or 0
        max_wall = (
            scheduler_svc.estimate_max_wall_sec(tg_cfg, fallback) + _DURATION_OVERRUN_SEC
            if (tg_cfg or fallback)
            else 0
        )
        start_t = time.monotonic()
        last_abort_check = start_t
        last_anchor_check = start_t
        last_errors_pull = start_t
        last_jtl_pull = start_t
        any_failed = False
        early_aborted = False
        # P0 #4：追踪取消状态持续时间，避免永久等待 agent 响应
        cancelling_since: float | None = None

        while True:
            self._update_run(last_heartbeat_at=dj_timezone.now())

            with self._agent_runs_lock:
                pending = [
                    (lg_id, info) for lg_id, info in self._agent_runs.items()
                    if not info['finished']
                ]

            if not pending:
                break

            now = time.monotonic()

            # P0 #4：取消超时处理
            if self._cancelled.is_set():
                if cancelling_since is None:
                    cancelling_since = now
                    self._append_runtime_log('WARN', f'已进入取消流程，等待 {len(pending)} 台 agent 响应...')
                else:
                    elapsed = now - cancelling_since
                    # 取消超时：超过 GRACEFUL + SIGTERM 时间后强制标记为 cancelled
                    cancel_timeout = _GRACEFUL_TIMEOUT_SEC + _SIGTERM_TIMEOUT_SEC + 5
                    if elapsed > cancel_timeout:
                        self._append_runtime_log(
                            'WARN',
                            f'取消超时（已等待 {int(elapsed)}s > {cancel_timeout}s），强制标记为 cancelled',
                        )
                        self._update_run(
                            status=RunStatus.CANCELLED,
                            error_message=f'取消请求超时（{int(elapsed)}s 无响应），系统强制终止',
                            finished_at=dj_timezone.now(),
                        )
                        # 标记所有 agent 为已完成（避免后续处理）
                        with self._agent_runs_lock:
                            for lg_id, info in self._agent_runs.items():
                                info['finished'] = True
                        return 1  # 非零表示异常退出
            else:
                cancelling_since = None

            # § 12 S1：实时锚点扫描（first_sample / first_error / first_5xx）
            # 分布式时本地 results.jtl 还没合并 → JTL 扫描会自动 skip；first_error 走
            # InfluxDB 查得到（所有 agent 写同一 measurement）。
            if (now - last_anchor_check) > _RUNTIME_ANCHOR_INTERVAL_SEC:
                last_anchor_check = now
                self._record_runtime_anchors()

            # 周期性拉 agent errors.xml 到主控（覆盖写 errors_<pod>.xml）。
            # JMeter SimpleDataWriter 流式 append，运行中文件已有部分失败样本 body；
            # 主控 aggregates 端点 iterparse(recover=True) 能读未闭合 XML。
            # 不拉 → 运行中 body_index 空 → message 列 100% 走 HTTP_REASON 兜底。
            if (now - last_errors_pull) > _ERRORS_XML_PULL_INTERVAL_SEC:
                last_errors_pull = now
                self._pull_agent_errors_xml(run_dir)

            # 周期性拉 agent results.jtl 到主控 + merge 到 <run_dir>/results.jtl。
            # 聚合端点（error-samples?aggregate / sampler-stats）扫的就是这个文件；
            # 不拉 → 运行中聚合表只能等所有 agent 终态后才有数据（用户看到的「暂无错误样本」）。
            if (now - last_jtl_pull) > _PULL_JTL_INTERVAL_SEC:
                last_jtl_pull = now
                self._pull_agent_jtls_and_merge(run_dir)

            # P0 #3 early abort gate（与单机版同逻辑）：grace 后查最近 30s 错误率
            if (
                not early_aborted
                and (now - start_t) > _EARLY_ABORT_GRACE_SEC
                and (now - last_abort_check) > _EARLY_ABORT_CHECK_INTERVAL_SEC
            ):
                last_abort_check = now
                abort_msg = self._check_early_abort()
                if abort_msg:
                    early_aborted = True
                    self._early_aborted = True
                    self._append_runtime_log('ERROR', f'early abort 触发：{abort_msg.splitlines()[0]}')
                    self._record_event_anchor(
                        'error_rate_breached',
                        ts_ms=int(time.time() * 1000),
                        metadata={'message': abort_msg[:200]},
                    )
                    self._update_run(
                        status=RunStatus.CANCELLING,
                        error_message=abort_msg,
                    )
                    # 广播 cancel 给所有 pending agent
                    for lg_id, info in pending:
                        try:
                            requests.post(
                                f'{info["base_url"]}/runs/{info["agent_run_id"]}/cancel',
                                timeout=5, headers=self._agent_headers(),
                            )
                        except requests.RequestException:
                            pass
                    # _on_finish 终态决策时按 status=CANCELLING 走 cancelled 分支会丢
                    # error_message——这里改预期：循环退出后单独标 failed
                    # 标 failed 而非 cancelled——平台主动判定无效
                    # 这里不能立即 break，要等所有 agent 拿到终态；下个循环 cancel
                    # 完成后 pending 空自然 break

            if max_wall and (now - start_t) > max_wall:
                # duration 超时：广播 cancel，标 timeout
                self._append_runtime_log(
                    'WARN',
                    f'分布式 duration 超时兜底（实际 {int(now - start_t)}s > 上限 {int(max_wall)}s）'
                    f'→ 广播 cancel 给 {len(pending)} 台 agent',
                )
                self._update_run(status=RunStatus.CANCELLING)
                for lg_id, info in pending:
                    try:
                        requests.post(
                            f'{info["base_url"]}/runs/{info["agent_run_id"]}/cancel',
                            timeout=5, headers=self._agent_headers(),
                        )
                    except requests.RequestException:
                        pass
                self._update_run(status=RunStatus.TIMEOUT)

            # P0 #4：最大运行时长限制（防止僵尸任务）
            if _MAX_RUN_DURATION_SEC > 0 and (now - start_t) > _MAX_RUN_DURATION_SEC:
                self._append_runtime_log(
                    'WARN',
                    f'分布式任务最大运行时长已达上限（{_MAX_RUN_DURATION_SEC}s = {_MAX_RUN_DURATION_SEC // 3600}h）'
                    f'→ 广播 cancel 给 {len(pending)} 台 agent',
                )
                self._update_run(
                    status=RunStatus.CANCELLING,
                    error_message=f'任务运行时长超过上限（{_MAX_RUN_DURATION_SEC // 3600}小时），系统自动终止',
                )
                for lg_id, info in pending:
                    try:
                        requests.post(
                            f'{info["base_url"]}/runs/{info["agent_run_id"]}/cancel',
                            timeout=5, headers=self._agent_headers(),
                        )
                    except requests.RequestException:
                        pass
                self._update_run(status=RunStatus.TIMEOUT)

            for lg_id, info in pending:
                try:
                    r = requests.get(
                        f'{info["base_url"]}/runs/{info["agent_run_id"]}',
                        timeout=5, headers=self._agent_headers(),
                    )
                    if r.status_code != 200:
                        continue
                    st = r.json()
                except (requests.RequestException, ValueError):
                    continue
                if not st.get('is_running'):
                    info['finished'] = True
                    info['exit_code'] = st.get('exit_code')
                    ec = st.get('exit_code') or 0
                    if ec != 0:
                        any_failed = True
                    self._append_runtime_log(
                        'INFO' if ec == 0 else 'WARN',
                        f'agent {info.get("pod_name", lg_id)} 退出 exit_code={ec}',
                    )

            time.sleep(_HEARTBEAT_INTERVAL_SEC)

        # 全部 agent 终态：拉 jtl
        jtl_paths: list[Path] = []
        with self._agent_runs_lock:
            agent_runs = list(self._agent_runs.values())
        for info in agent_runs:
            try:
                r = requests.get(
                    f'{info["base_url"]}/runs/{info["agent_run_id"]}/jtl',
                    timeout=60, headers=self._agent_headers(), stream=True,
                )
                if r.status_code == 200:
                    info['jtl_path'].parent.mkdir(parents=True, exist_ok=True)
                    with info['jtl_path'].open('wb') as f:
                        for chunk in r.iter_content(8192):
                            f.write(chunk)
                    jtl_paths.append(info['jtl_path'])
            except requests.RequestException:
                continue

        merged = run_dir / 'results.jtl'
        try:
            jtl_merger.merge_jtls(jtl_paths, merged)
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: jtl merge failed: {e}', file=sys.stderr)

        # 终态后再拉一次 errors.xml（兜底：JMeter 最后几条失败样本可能还在 buffer 里）。
        # 运行中已经周期性拉过（_ERRORS_XML_PULL_INTERVAL_SEC），这次相当于"最后一遍补刀"。
        self._pull_agent_errors_xml(run_dir)

        # agent 端清理（删 work_dir，避免 disk leak）
        for info in agent_runs:
            try:
                requests.delete(
                    f'{info["base_url"]}/runs/{info["agent_run_id"]}',
                    timeout=5, headers=self._agent_headers(),
                )
            except requests.RequestException:
                pass

        return 0 if not any_failed else 1

    # ── build + spawn ──────────────────────────────────────

    def _build_and_write_run_jmx(self) -> Path:
        from .jmeter import _atomic_write_bytes  # noqa: PLC0415
        run_dir = get_run_dir(self.run.run_id)
        run_jmx = run_dir / 'run.jmx'
        xml = jmx_svc.build_run_xml(
            self.run.task,
            inject_environment_dns=bool(self.run.task.environment_id),
            inject_backend_listener=True,
            inject_error_response_listener=True,  # 仅失败样本写 errors.xml 含 body
            run_id=self.run.run_id,
        )
        _atomic_write_bytes(run_jmx, xml)
        return run_jmx

    def _allocate_stop_port(self) -> int:
        """从 4445 起按 run_id hash 找一个空闲端口。"""
        offset = int(self.run.run_id, 16) % _STOPTEST_PORT_RANGE
        candidate = _STOPTEST_PORT_BASE + offset
        for _ in range(_STOPTEST_PORT_RANGE):
            if _is_port_free(candidate):
                return candidate
            candidate = _STOPTEST_PORT_BASE + ((candidate - _STOPTEST_PORT_BASE + 1) % _STOPTEST_PORT_RANGE)
        # 兜底：直接返起点；端口已用时 jmeter 会报错也能在心跳里看到
        return _STOPTEST_PORT_BASE

    def _spawn_jmeter(self, run_jmx: Path, stop_port: int) -> subprocess.Popen:
        run_dir = run_jmx.parent
        jtl = run_dir / 'results.jtl'
        log = run_dir / 'jmeter.log'
        # JMeter 自带 temp 收进 run 目录(随 run 归档/淘汰一起清),不漏到系统 /tmp。
        jtmp = run_dir / 'jtmp'
        try:
            jtmp.mkdir(parents=True, exist_ok=True)
        except OSError:
            jtmp = run_dir

        cmd = [
            str(get_jmeter_bin()),
            '-n',
            '-t', str(run_jmx),
            '-l', str(jtl),
            '-j', str(log),
            # 不再跑 `-e -o report/`:原生 HTML 报告改按需生成(POST generate-report,
            # jmeter -g)。避免每 run 跑完都耗时生成 + 留 50-200MB report/ + temp 残留;
            # 显示/分析全走终态入库的 DB,不依赖原生报告。
            f'-Jjmeterengine.nongui.port={stop_port}',
            f'-Djava.io.tmpdir={jtmp}',
            '-Jjmeterengine.stopfail.system.exit=false',
            '-Jjmeterengine.remote.system.exit=false',
            # 显式开启 JTL 关键字段保存，避免依赖 jmeter.properties 默认值（不同版本/环境会漂移）。
            # 影响 ErrorMessageTable / ErrorDetailList 能否拿到 message：
            #   response_message: HTTP responseMessage（"OK" / "Gateway Time-out" 等）
            #   assertion_results_failure_message: 断言失败原因（200 + success=false 时唯一信息）
            #   url: 错误样例下钻看请求 URL
            '-Jjmeter.save.saveservice.response_message=true',
            '-Jjmeter.save.saveservice.assertion_results_failure_message=true',
            '-Jjmeter.save.saveservice.url=true',
        ]

        # JMeter 需要 Java 17+。光靠 PATH 不够：JMeter 的 bin/jmeter shell
        # 脚本在 mac 上会调 /usr/libexec/java_home 探测，命中 stub /usr/bin/java
        # 后启动失败（连 jmeter.log 都来不及写）。复用 jmeter_runner 的 helper：
        # 显式塞 JAVA_HOME + PATH 兜底（与试跑用的同一逻辑）。
        env = _augmented_env()
        # 防止 JMeter 子进程把控制台编码搞坏（中文 testname 落 jmeter.log 时）
        env.setdefault('JAVA_TOOL_OPTIONS', '-Dfile.encoding=UTF-8')

        # Mac/Linux：让 JMeter 进新进程组，方便后面 SIGKILL 整组
        kwargs: dict = {
            'cwd': str(get_jmeter_home()),
            'env': env,
            'stdout': subprocess.DEVNULL,  # JMeter -j 写文件了，stdout 可丢
            'stderr': subprocess.STDOUT,
        }
        if os.name != 'nt':
            kwargs['preexec_fn'] = os.setsid
        else:
            kwargs['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP

        return subprocess.Popen(cmd, **kwargs)

    # ── heartbeat / cancel / kill ──────────────────────────

    def _heartbeat_loop(self, proc: subprocess.Popen) -> int:
        """每秒更新心跳；监听 cancel；检查 duration 超时；P0 #3 early abort 检查。"""
        from ..models import RunStatus  # noqa: PLC0415
        # P0 #1：max_wall 按 TG kind 算（旧公式 ramp+duration+60 不适配 plugin TG）
        tg_cfg = self.run.task.thread_groups_config or []
        fallback = self.run.duration_seconds or 0
        max_wall = (
            scheduler_svc.estimate_max_wall_sec(tg_cfg, fallback) + _DURATION_OVERRUN_SEC
            if (tg_cfg or fallback)
            else 0
        )
        start_t = time.monotonic()
        last_abort_check = start_t
        last_anchor_check = start_t

        while True:
            ret = proc.poll()
            if ret is not None:
                return ret

            self._update_run(last_heartbeat_at=dj_timezone.now())

            if self._cancelled.is_set():
                return self._wait_or_kill(proc)

            now = time.monotonic()

            # § 12 S1：实时锚点扫描（first_sample / first_error / first_5xx）
            if (now - last_anchor_check) > _RUNTIME_ANCHOR_INTERVAL_SEC:
                last_anchor_check = now
                self._record_runtime_anchors()

            # P0 #3 early abort gate：grace 期后每 INTERVAL 秒查一次，命中即 cancel
            if (
                (now - start_t) > _EARLY_ABORT_GRACE_SEC
                and (now - last_abort_check) > _EARLY_ABORT_CHECK_INTERVAL_SEC
            ):
                last_abort_check = now
                abort_msg = self._check_early_abort()
                if abort_msg:
                    self._early_aborted = True
                    self._append_runtime_log('ERROR', f'early abort 触发：{abort_msg.splitlines()[0]}')
                    self._record_event_anchor(
                        'error_rate_breached',
                        ts_ms=int(time.time() * 1000),
                        metadata={'message': abort_msg[:200]},
                    )
                    self._update_run(
                        status=RunStatus.CANCELLING,
                        error_message=abort_msg,
                    )
                    self._send_stoptest()
                    exit_code = self._wait_or_kill(proc)
                    # 标 failed 而非 cancelled——这是平台主动判定无效，非用户取消
                    self._update_run(status=RunStatus.FAILED)
                    return exit_code

            if max_wall and (now - start_t) > max_wall:
                # duration 超时兜底：强制 graceful 停
                self._append_runtime_log(
                    'WARN', f'duration 超时兜底（实际 {int(now - start_t)}s > 上限 {int(max_wall)}s）→ 强制 stop',
                )
                self._update_run(status=RunStatus.CANCELLING)
                self._send_stoptest()
                exit_code = self._wait_or_kill(proc)
                # 标 timeout 而不是 cancelled（用户没主动按）
                self._update_run(status=RunStatus.TIMEOUT)
                return exit_code

            time.sleep(_HEARTBEAT_INTERVAL_SEC)

    def _check_early_abort(self) -> str | None:
        """P0 #3：查最近 30s 错误率，命中 abort 阈值时返回错误说明字符串，否则 None。"""
        result = influxdb_svc.query_recent_window_error_rate(
            self.run.run_id, window_sec=_EARLY_ABORT_WINDOW_SEC,
        )
        if not result:
            return None  # InfluxDB 不可达 / 无数据 → 不 abort
        total, errors, error_rate = result
        if total < _EARLY_ABORT_MIN_TOTAL:
            return None  # 样本量太少不下结论（可能 ramp 还没开始喷流量）
        if error_rate < _EARLY_ABORT_THRESHOLD:
            return None
        pct = error_rate * 100
        return (
            f'测试自动中止：最近 {_EARLY_ABORT_WINDOW_SEC}s 错误率 {pct:.1f}%（≥ '
            f'{int(_EARLY_ABORT_THRESHOLD * 100)}% 阈值），共 {total} 样本 / {errors} 失败。'
            f'常见原因：CSVDataSet 路径不可达 / 登录变量未注入 / 业务接口路径错。'
            f'查 jmeter.log 与错误明细 tab 定位根因后重跑。'
        )

    def _send_stoptest(self) -> None:
        """连 JMeter 的 nongui.port 发 'StopTestNow'。失败静默——心跳会兜底升级 KILL。"""
        port = self.run.stop_port or _STOPTEST_PORT_BASE
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=3) as s:
                s.sendall(b'StopTestNow\r\n')
        except OSError:
            pass

    def _wait_or_kill(self, proc: subprocess.Popen) -> int:
        """graceful → SIGTERM → SIGKILL。返 exit code。"""
        # 已发 stoptest（cancel() 里发过）
        try:
            return proc.wait(timeout=_GRACEFUL_TIMEOUT_SEC)
        except subprocess.TimeoutExpired:
            pass
        # 升级 SIGTERM
        try:
            if os.name != 'nt':
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            else:
                proc.terminate()
        except OSError:
            pass
        try:
            return proc.wait(timeout=_SIGTERM_TIMEOUT_SEC)
        except subprocess.TimeoutExpired:
            pass
        # 升级 SIGKILL
        try:
            if os.name != 'nt':
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass
        try:
            return proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return -9

    # ── finalize ───────────────────────────────────────────

    def _on_finish(self, exit_code: int) -> None:
        """根据当前 status + exit code 决定终态；解析 .jtl 填总结指标；触发归档。"""
        from ..models import RunStatus, TaskRun  # noqa: PLC0415
        # 重新拉一遍最新 run（cancel 期间可能已经被改成 cancelling/timeout）
        run = TaskRun.objects.get(pk=self.run.pk)

        # 总结指标：优先从 InfluxDB 拿，失败回退到 JTL
        summary = influxdb_svc.query_run_summary(run.run_id)
        if summary['total_requests'] == 0:
            summary = _summarize_jtl(get_run_dir(run.run_id) / 'results.jtl')

        # § 12 S2：error_breakdown 总是来自 JTL（InfluxDB summary 不含分桶字段）。
        # 即使 InfluxDB summary 命中也补扫一次 JTL 算分桶——_summarize_jtl 已经
        # 是 JTL 全扫，体积小（终态 JTL 一般 < 100MB）。
        if 'error_breakdown' not in summary:
            jtl_summary = _summarize_jtl(get_run_dir(run.run_id) / 'results.jtl')
            summary['error_breakdown'] = jtl_summary.get('error_breakdown', {})
            # avg_rps 以 JTL 为准：JTL 有每条样本的真实时间戳，算出来是精确值；
            # InfluxDB 那边只能按上报点推断跨度，且历史上出过"虚高 5 倍"的坑。
            # 同时保证执行页 KPI 与接口统计表（走 jtl_analysis）显示同一个数字。
            jtl_rps = jtl_summary.get('avg_rps') or 0
            if jtl_rps > 0:
                summary['avg_rps'] = jtl_rps

        status_update = {
            'finished_at': dj_timezone.now(),
            'avg_rps': summary.get('avg_rps', 0),
            'p99_ms': summary.get('p99_ms', 0),
            'error_rate': summary.get('error_rate', 0),
            'total_requests': summary.get('total_requests', 0),
            'error_breakdown': summary.get('error_breakdown') or {},
        }

        # 终态决策
        if self._early_aborted:
            # P0 #3：平台 early abort（用户没主动按）→ failed 而非 cancelled；
            # error_message 已经在 _check_early_abort 时写过，保留
            status_update['status'] = RunStatus.FAILED
        elif run.status == RunStatus.CANCELLING:
            status_update['status'] = RunStatus.CANCELLED
        elif run.status == RunStatus.TIMEOUT:
            status_update['status'] = RunStatus.TIMEOUT
        elif exit_code == 0:
            # 阶段 0 踩过：JMeter 主进程 exit 0 但 thread 全因 CSV/init 失败 0 sampler，
            # 不能误标 success。total_requests=0 时降级 failed + 指引看 jmeter.log。
            if (summary.get('total_requests') or 0) == 0:
                status_update['status'] = RunStatus.FAILED
                if not run.error_message:
                    status_update['error_message'] = (
                        'JMeter 子进程退出 0 但未产生任何 sample。常见原因：'
                        'CSVDataSet 文件路径错误 / Thread init 阶段抛异常 / 全部 sampler 被禁。'
                        '详情见 jmeter.log（runs/<run_id>/jmeter.log）'
                    )
            else:
                status_update['status'] = RunStatus.SUCCESS
        else:
            status_update['status'] = RunStatus.FAILED
            # 保留具体错误（_run_distributed 等子流程已写入），仅在为空时填通用信息
            if not run.error_message:
                status_update['error_message'] = (
                    f'JMeter 子进程异常退出（exit={exit_code}），详情见 jmeter.log'
                )

        TaskRun.objects.filter(pk=run.pk).update(**status_update)

        # 释放本 run 占用的压力机，让它们立刻回到可选列表（不用等 30s 心跳）
        try:
            self._mark_generators(list(run.load_generators.all()), busy=False)
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: 释放压力机失败: {e}', file=sys.stderr)

        final_status = status_update.get('status', '?')
        total = summary.get('total_requests') or 0
        err_rate = summary.get('error_rate') or 0
        self._append_runtime_log(
            'INFO',
            f'终态决策：status={final_status} '
            f'(total_samples={total}, error_rate={err_rate:.2f}%, exit_code={exit_code})',
        )

        # § 12 S1：写阶段事件锚点（ramp_done / hold_start / shutdown_start）+
        # 扫 InfluxDB 补 first_error。同步写表，体量小（< 10 条），失败静默不阻塞。
        try:
            self._record_phase_anchors_for_run(run)
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: phase anchors record failed: {e}', file=sys.stderr)

        # 终态分析数据入库(接口统计/错误聚合/并发/延迟/错误时序)→ 删 errors.xml。
        # 必须在 cleanup_old_runs 之前(否则本 run 可能被淘汰、文件先没了)。
        try:
            _extract_and_persist_analysis(run)
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: analysis persist failed: {e}', file=sys.stderr)

        # 预热趋势指标缓存：大 run 现查 InfluxDB 要几十秒，后台算好落盘，
        # 用户打开历史直接读文件。daemon 线程，不拖慢终态流程。
        try:
            import threading  # noqa: PLC0415
            from . import influxdb as _influx  # noqa: PLC0415
            from django.db import close_old_connections  # noqa: PLC0415

            def _warm(r=run):
                try:
                    _influx.warm_run_metrics_cache(r)
                except Exception as e:  # noqa: BLE001
                    print(f'[executor] WARN: metrics cache warm failed: {e}', file=sys.stderr)
                finally:
                    close_old_connections()

            threading.Thread(target=_warm, name=f'metrics-warm-{run.run_id}', daemon=True).start()
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: metrics cache warm spawn failed: {e}', file=sys.stderr)

        # 旧 run 淘汰(留最近 N 个,超出整删 + 清 InfluxDB;分析数据已入 DB,查历史走库)
        try:
            cleanup_old_runs(keep=_RUN_KEEP_COUNT)
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: cleanup_old_runs failed: {e}',
                  file=sys.stderr)

        # P3 § 11：异步触发 Pinpoint slow trace 拉取（v1.3）。
        # daemon thread + 失败静默——不阻塞 _on_finish 主流程；PinpointConfig
        # 禁用 / 不可达时 collector 内部 skip。仅 success 终态拉（其他终态业务
        # 可能没真跑业务请求，trace 也意义不大）。
        if status_update.get('status') == RunStatus.SUCCESS:
            try:
                # 重新读最新 run 对象（_update_run 后内存版才齐全 finished_at 等字段）
                run_for_pinpoint = TaskRun.objects.get(pk=run.pk)
                threading.Thread(
                    target=self._collect_pinpoint_safely,
                    args=(run_for_pinpoint,),
                    name=f'pinpoint-collect-{run.run_id}',
                    daemon=True,
                ).start()
            except Exception as e:  # noqa: BLE001
                print(f'[executor] WARN: pinpoint collect dispatch failed: {e}',
                      file=sys.stderr)

        # 服务诊断快照：把每个被压测服务的 拓扑/Pinpoint/Pod时序 抽进 DB，历史 run 秒开
        # （不再慢吞吞实时拉）。daemon thread + 失败静默，不阻塞 _on_finish。
        if run.task.service_names:
            try:
                run_for_diag = TaskRun.objects.get(pk=run.pk)
                threading.Thread(
                    target=self._snapshot_diagnosis_safely,
                    args=(run_for_diag,),
                    name=f'diag-snapshot-{run.run_id}',
                    daemon=True,
                ).start()
            except Exception as e:  # noqa: BLE001
                print(f'[executor] WARN: diagnosis snapshot dispatch failed: {e}',
                      file=sys.stderr)

    def _snapshot_diagnosis_safely(self, run) -> None:
        """终态服务诊断快照（daemon thread 内调，失败静默）。"""
        try:
            from .diagnosis import snapshot_run  # noqa: PLC0415
            n = snapshot_run(run)
            print(f'[executor] diagnosis snapshot done: {n} services (run={run.run_id})',
                  file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: diagnosis snapshot failed: {e}', file=sys.stderr)

    def _pre_record_phase_anchors(self) -> None:
        """§ 12 S1：run 进入 RUNNING 后立即把 phase 边界事件预写入（基于 task config
        + started_at 推算）。这样进度条第一时间就有精确边界，不靠 phaseSegments 的
        本地 fallback。失败静默——锚点缺失不阻塞 run。"""
        try:
            if not self.run.started_at:
                return
            started_ms = int(self.run.started_at.timestamp() * 1000)
            anchors = scheduler_svc.estimate_phase_anchors_sec(
                self.run.task.thread_groups_config or []
            )
            if not anchors:
                return
            for event_type, sec_key in [
                ('ramp_done', 'ramp_done_sec'),
                ('hold_start', 'hold_start_sec'),
                ('shutdown_start', 'shutdown_start_sec'),
            ]:
                sec = anchors.get(sec_key)
                if sec is None or sec < 0:
                    continue
                if event_type in self._anchors_recorded:
                    continue
                self._record_event_anchor(
                    event_type, started_ms + sec * 1000,
                    metadata={'phase_offset_sec': sec},
                )
                self._anchors_recorded.add(event_type)
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: pre-record phase anchors: {e}', file=sys.stderr)

    def _record_runtime_anchors(self) -> None:
        """§ 12 S1：heartbeat 里增量写 first_sample / first_error / first_5xx。
        已写过的用 self._anchors_recorded 缓存，避免每次都开 JTL 文件。
        分布式时 results.jtl 在 _on_finish 才合并，期间 JTL 扫描自然 skip；
        first_error 仍能通过 InfluxDB 查到（每台 agent 都写同一 measurement）。"""
        needs = {'first_sample', 'first_error', 'first_5xx'} - self._anchors_recorded
        if not needs:
            return

        # first_error: 扫 InfluxDB error_count
        if 'first_error' in needs:
            try:
                metrics = influxdb_svc.query_run_realtime(self.run.run_id)
                err_pts = (metrics or {}).get('overall', {}).get('error_count') or []
                for ts_ms, val in err_pts:
                    if val and val > 0:
                        self._record_event_anchor(
                            'first_error', int(ts_ms),
                            metadata={'error_count': int(val)},
                        )
                        self._anchors_recorded.add('first_error')
                        break
            except Exception as e:  # noqa: BLE001
                print(f'[executor] WARN: first_error realtime scan: {e}', file=sys.stderr)

        # first_sample / first_5xx: 扫本地 results.jtl 第一行 / 第一条 5xx
        if {'first_sample', 'first_5xx'} & needs:
            try:
                import csv as _csv  # noqa: PLC0415
                jtl_path = get_run_dir(self.run.run_id) / 'results.jtl'
                if jtl_path.exists() and jtl_path.stat().st_size > 0:
                    with jtl_path.open('r', encoding='utf-8', errors='replace') as f:
                        reader = _csv.DictReader(f)
                        for row in reader:
                            ts = int(row.get('timeStamp') or 0)
                            if ts <= 0:
                                continue
                            if 'first_sample' not in self._anchors_recorded:
                                self._record_event_anchor('first_sample', ts)
                                self._anchors_recorded.add('first_sample')
                            if 'first_5xx' not in self._anchors_recorded:
                                code = (row.get('responseCode') or '').strip()
                                success = (row.get('success') or '').lower()
                                if success != 'true' and code.startswith('5') and len(code) == 3:
                                    self._record_event_anchor(
                                        'first_5xx', ts,
                                        metadata={'response_code': code},
                                    )
                                    self._anchors_recorded.add('first_5xx')
                            if {'first_sample', 'first_5xx'}.issubset(self._anchors_recorded):
                                break
            except Exception as e:  # noqa: BLE001
                print(f'[executor] WARN: first_sample/5xx realtime scan: {e}', file=sys.stderr)

    def _record_event_anchor(self, event_type: str, ts_ms: int, metadata: dict | None = None) -> None:
        """§ 12 S1：往 RunEventAnchor 写一条事件锚点。失败静默——事件锚点是辅助
        信号，不阻塞 run 终态。"""
        try:
            from ..models import RunEventAnchor  # noqa: PLC0415
            RunEventAnchor.objects.create(
                run=self.run,
                event_type=event_type,
                ts_ms=int(ts_ms),
                metadata=metadata or {},
            )
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: event anchor write failed ({event_type}): {e}',
                  file=sys.stderr)

    def _record_phase_anchors_for_run(self, run) -> None:
        """§ 12 S1：基于 run.started_at + task.thread_groups_config 算阶段锚点
        （ramp_done / hold_start / shutdown_start）+ 扫 InfluxDB 补 first_error。

        多 TG 时取首个（与 § 4 主场景决策一致）；TG kind 未知时跳过阶段锚点。
        InfluxDB 不可达时 first_error 跳过。整流程失败静默。
        """
        from ..models import RunEventAnchor  # noqa: PLC0415
        if not run.started_at:
            return
        started_ms = int(run.started_at.timestamp() * 1000)

        # 1) 阶段锚点（来自 task config + 实际起始时刻）
        anchors = scheduler_svc.estimate_phase_anchors_sec(run.task.thread_groups_config or [])
        if anchors:
            for event_type, sec_key in [
                ('ramp_done', 'ramp_done_sec'),
                ('hold_start', 'hold_start_sec'),
                ('shutdown_start', 'shutdown_start_sec'),
            ]:
                sec = anchors.get(sec_key)
                if sec is None or sec < 0:
                    continue
                # 同 ts 不写两次（hold_start 和 ramp_done 时刻经常一致）
                ts_ms = started_ms + sec * 1000
                if RunEventAnchor.objects.filter(
                    run=run, event_type=event_type, ts_ms=ts_ms,
                ).exists():
                    continue
                try:
                    RunEventAnchor.objects.create(
                        run=run, event_type=event_type, ts_ms=ts_ms,
                        metadata={'phase_offset_sec': sec},
                    )
                except Exception as e:  # noqa: BLE001
                    print(f'[executor] WARN: phase anchor {event_type}: {e}', file=sys.stderr)

        # 2) first_error：扫 InfluxDB 找第一个 error_count > 0 的 ts
        try:
            metrics = influxdb_svc.query_run_realtime(run.run_id)
            err_pts = (metrics or {}).get('overall', {}).get('error_count') or []
            for ts_ms, val in err_pts:
                if val and val > 0:
                    if not RunEventAnchor.objects.filter(
                        run=run, event_type='first_error',
                    ).exists():
                        RunEventAnchor.objects.create(
                            run=run, event_type='first_error',
                            ts_ms=int(ts_ms),
                            metadata={'error_count': int(val)},
                        )
                    break
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: first_error scan: {e}', file=sys.stderr)

        # 3) first_sample + first_5xx：扫 results.jtl 第一行 / 第一条 5xx
        try:
            import csv as _csv  # noqa: PLC0415
            jtl_path = get_run_dir(run.run_id) / 'results.jtl'
            if jtl_path.exists() and jtl_path.stat().st_size > 0:
                with jtl_path.open('r', encoding='utf-8', errors='replace') as f:
                    reader = _csv.DictReader(f)
                    saw_first_sample = False
                    saw_first_5xx = False
                    for row in reader:
                        ts = int(row.get('timeStamp') or 0)
                        if ts <= 0:
                            continue
                        if not saw_first_sample:
                            if not RunEventAnchor.objects.filter(
                                run=run, event_type='first_sample',
                            ).exists():
                                RunEventAnchor.objects.create(
                                    run=run, event_type='first_sample', ts_ms=ts,
                                )
                            saw_first_sample = True
                        if not saw_first_5xx:
                            code = (row.get('responseCode') or '').strip()
                            success = (row.get('success') or '').lower()
                            if success != 'true' and code.startswith('5') and len(code) == 3:
                                if not RunEventAnchor.objects.filter(
                                    run=run, event_type='first_5xx',
                                ).exists():
                                    RunEventAnchor.objects.create(
                                        run=run, event_type='first_5xx', ts_ms=ts,
                                        metadata={'response_code': code},
                                    )
                                saw_first_5xx = True
                        if saw_first_sample and saw_first_5xx:
                            break
        except Exception as e:  # noqa: BLE001
            print(f'[executor] WARN: first_sample/5xx scan: {e}', file=sys.stderr)

    def _collect_pinpoint_safely(self, run) -> None:
        """daemon thread 入口；任何异常都吞掉，pinpoint_collector 自身已 fail-fast。"""
        close_old_connections()  # 子线程必须自己管 DB 连接
        try:
            stat = pinpoint_collector_svc.collect_for_run(run)
            if stat:
                print(f'[pinpoint] run={run.run_id} collected: {stat}', file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            print(f'[pinpoint] run={run.run_id} collect error: {e}', file=sys.stderr)
        finally:
            close_old_connections()

    # ── DB helper ──────────────────────────────────────────

    def _update_run(self, **fields) -> None:
        from ..models import TaskRun  # noqa: PLC0415
        if not fields:
            return
        TaskRun.objects.filter(pk=self.run.pk).update(**fields)
        # 同步内存里的 run 对象（部分字段后续步骤用）
        for k, v in fields.items():
            setattr(self.run, k, v)


# ── module-level helpers ───────────────────────────────────


def _is_port_free(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(('127.0.0.1', port))
            return True
    except OSError:
        return False


def _summarize_jtl(jtl_path: Path) -> dict:
    """退路：InfluxDB 拿不到时直接读 results.jtl 算总结指标。

    JTL 默认列：timeStamp,elapsed,label,responseCode,responseMessage,threadName,
    dataType,success,failureMessage,bytes,sentBytes,grpThreads,allThreads,
    URL,Latency,IdleTime,Connect

    § 12 S2：同时按 jmeter_runner.classify_jtl_error 算 error_breakdown 5 桶。
    内存有界：用定长直方图算 p99(原来收集全部 elapsed 的 list 在 GB 级 JTL 会 OOM)。
    """
    from .jmeter_runner import classify_jtl_error, empty_error_breakdown  # noqa: PLC0415
    from .jtl_analysis import LatencyHistogram  # noqa: PLC0415
    empty = {
        'avg_rps': 0, 'p99_ms': 0, 'error_rate': 0, 'total_requests': 0,
        'error_breakdown': empty_error_breakdown(),
    }
    if not jtl_path.exists() or jtl_path.stat().st_size == 0:
        return empty

    hist = LatencyHistogram()
    error_count = 0
    total = 0
    first_ts: int | None = None
    last_ts: int | None = None
    error_breakdown = empty_error_breakdown()

    try:
        with jtl_path.open('r', encoding='utf-8', errors='replace') as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    ts = int(row['timeStamp'])
                    elapsed = int(row['elapsed'])
                except (KeyError, ValueError):
                    continue
                total += 1
                hist.add(elapsed)
                if first_ts is None:
                    first_ts = ts
                last_ts = ts
                success = (row.get('success') or '').lower() == 'true'
                if not success:
                    error_count += 1
                    bucket = classify_jtl_error(row)
                    error_breakdown[bucket] = error_breakdown.get(bucket, 0) + 1
    except OSError:
        return empty

    avg_rps = 0.0
    if first_ts and last_ts and last_ts > first_ts and total > 0:
        span_sec = (last_ts - first_ts) / 1000.0
        if span_sec > 0:
            avg_rps = total / span_sec

    return {
        'avg_rps': avg_rps,
        'p99_ms': hist.percentile(99),
        'error_rate': (error_count / total * 100) if total else 0,
        'total_requests': total,
        'error_breakdown': error_breakdown,
    }


def _extract_and_persist_analysis(run) -> None:
    """终态把分析数据从 JTL/errors.xml 抽进 DB,然后删 errors.xml(数据已入库)。

    显示 / 查历史走 DB,不再依赖原始文件还在(results.jtl 留供按需生成原生报告)。
    复用 services/jtl_analysis 的纯计算函数(端点 DB 无数据时也用同一套兜底)。
    失败不阻断终态 —— 端点会回退到文件扫描。
    """
    from ..models import RunSamplerStat, RunErrorAggregate, RunAnalysis  # noqa: PLC0415
    from . import jtl_analysis as ja  # noqa: PLC0415
    run_dir = get_run_dir(run.run_id)
    jtl = run_dir / 'results.jtl'
    if not jtl.exists() or jtl.stat().st_size == 0:
        return

    sampler_stats = ja.compute_sampler_stats(jtl)
    error_aggs = ja.compute_error_aggregates(jtl, run_dir)
    concurrency = ja.compute_concurrency(run_dir)
    latency = ja.compute_latency_breakdown(jtl)
    error_ts = ja.compute_error_breakdown_ts(jtl)
    # 真·每秒整体延迟分位(替代 InfluxDB 跨 agent 平均预聚合分位的 p99 虚高)
    latency_overall = ja.compute_latency_timeseries(jtl)

    # 幂等：重算时先清旧行(同 run 重新终态/调试)
    RunSamplerStat.objects.filter(run=run).delete()
    RunErrorAggregate.objects.filter(run=run).delete()
    if sampler_stats:
        RunSamplerStat.objects.bulk_create([
            RunSamplerStat(run=run, **s) for s in sampler_stats
        ])
    if error_aggs:
        RunErrorAggregate.objects.bulk_create([
            RunErrorAggregate(run=run, **a) for a in error_aggs
        ])
    RunAnalysis.objects.update_or_create(
        run=run,
        defaults={
            'concurrency': concurrency,
            'latency_breakdown': latency,
            'error_breakdown_ts': error_ts,
            'latency_overall': latency_overall,
        },
    )

    # 数据已入库 → 删 errors.xml(失败样本 body 已抽进 RunErrorAggregate)。
    # results.jtl 保留(供按需生成原生报告;生成后或淘汰时再删)。
    for x in run_dir.glob('errors*.xml'):
        try:
            x.unlink()
        except OSError:
            pass
