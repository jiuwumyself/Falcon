"""
系统设置后台 API（/api/performance/settings/…）。

前端 /settings 管理台用，替代原先跳 Django 原生 /admin/ 的做法。业务侧原有的只读
端点（/environments/、/services/、/load-generators/ …）保持不动，这里单独一套可写端点，
避免改动 Step 1-3 依赖的序列化形状。

敏感字段（token / password）一律 write_only：读接口只返回 `xxx_set: bool`，
提交空串 = 不修改，提交 null = 清空。
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.response import Response

from .models import (
    ArthasConfig, BackendListenerConfig, Environment, LoadGenerator,
    LoadGeneratorStatus, PinpointConfig, PrometheusDataSource, Service, Task,
    TaskRun, TaskSchedule, TaskScheduleType,
)


# ── 通用：敏感字段处理 ──────────────────────────────────────────────────

class SecretMixin:
    """`secret_fields` 里的字段：读时不返回值，只返回 `<f>_set`；写时空串忽略。"""
    secret_fields: tuple[str, ...] = ()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for f in self.secret_fields:
            data.pop(f, None)
            data[f'{f}_set'] = bool(getattr(instance, f, ''))
        return data

    def validate(self, attrs):
        attrs = super().validate(attrs)
        for f in self.secret_fields:
            if f in attrs:
                v = attrs[f]
                if v is None:
                    attrs[f] = ''          # null → 显式清空
                elif v == '':
                    attrs.pop(f)           # 空串 → 不修改
        return attrs


def _secret_field():
    return serializers.CharField(
        write_only=True, required=False, allow_blank=True, allow_null=True,
    )


# ── 压测环境 ────────────────────────────────────────────────────────────

class HostEntrySerializer(serializers.Serializer):
    hostname = serializers.CharField(max_length=253)
    ip = serializers.IPAddressField()


class EnvironmentAdminSerializer(serializers.ModelSerializer):
    host_entries = serializers.ListField(child=serializers.JSONField(), required=False)

    class Meta:
        model = Environment
        fields = ['id', 'name', 'description', 'is_default', 'host_entries',
                  'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def to_representation(self, instance):
        # 与压测时 DNS 注入同一套解析（jmx._parse_host_entry）：老数据里的
        # "# 注释" 行、"ip host # 备注" 行在这里就被剔除/清洗，前端看到的即实际生效的
        from .services.jmx import _parse_host_entry  # noqa: PLC0415
        data = super().to_representation(instance)
        data['host_entries'] = [
            {'hostname': h, 'ip': i}
            for e in (data.get('host_entries') or [])
            if (p := _parse_host_entry(e))
            for h, i in [p]
        ]
        return data

    def validate_host_entries(self, value):
        # 兼容老数据的 "ip hostname" 字符串格式，统一收敛成 {hostname, ip}
        out, seen = [], set()
        from .services.jmx import _parse_host_entry  # noqa: PLC0415
        for raw in value or []:
            if isinstance(raw, str):
                p = _parse_host_entry(raw)
                if p is None:
                    continue           # 注释行 / 空行
                raw = {'hostname': p[0], 'ip': p[1]}
            s = HostEntrySerializer(data=raw)
            s.is_valid(raise_exception=True)
            host = s.validated_data['hostname'].strip().lower()
            if host in seen:
                raise serializers.ValidationError(f'域名重复：{host}')
            seen.add(host)
            out.append({'hostname': host, 'ip': s.validated_data['ip']})
        return out

    @transaction.atomic
    def save(self, **kwargs):
        obj = super().save(**kwargs)
        if obj.is_default:
            Environment.objects.exclude(pk=obj.pk).filter(is_default=True).update(is_default=False)
        return obj


class EnvironmentAdminViewSet(viewsets.ModelViewSet):
    queryset = Environment.objects.all()
    serializer_class = EnvironmentAdminSerializer
    pagination_class = None

    def destroy(self, request, *args, **kwargs):
        env = self.get_object()
        used = Task.objects.filter(environment=env).count()
        if used:
            return Response(
                {'detail': f'有 {used} 个任务在用这个环境，先在任务里换掉再删除'},
                status=status.HTTP_409_CONFLICT,
            )
        return super().destroy(request, *args, **kwargs)


# ── 被压测服务 ──────────────────────────────────────────────────────────

class ServiceAdminSerializer(serializers.ModelSerializer):
    class Meta:
        model = Service
        fields = ['id', 'name', 'description', 'base_url', 'grafana_url',
                  'pinpoint_app', 'grafana_panels', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_grafana_panels(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError('必须是数组')
        out = []
        for p in value:
            if not isinstance(p, dict) or not p.get('url'):
                raise serializers.ValidationError('每个面板都需要 url')
            t = p.get('type') or 'service'
            if t not in ('service', 'trace', 'jvm'):
                raise serializers.ValidationError(f'type 只能是 service / trace / jvm：{t}')
            out.append({'name': p.get('name') or '', 'url': p['url'], 'type': t})
        return out


class ServiceAdminViewSet(viewsets.ModelViewSet):
    queryset = Service.objects.all()
    serializer_class = ServiceAdminSerializer
    pagination_class = None


# ── Prometheus 数据源 ──────────────────────────────────────────────────

class PrometheusAdminSerializer(SecretMixin, serializers.ModelSerializer):
    secret_fields = ('auth_token',)
    auth_token = _secret_field()

    class Meta:
        model = PrometheusDataSource
        fields = ['id', 'name', 'url', 'auth_token', 'enabled', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']


class PrometheusAdminViewSet(viewsets.ModelViewSet):
    queryset = PrometheusDataSource.objects.all()   # 含禁用的（业务端点只列启用的）
    serializer_class = PrometheusAdminSerializer
    pagination_class = None


# ── 压力机 ──────────────────────────────────────────────────────────────

class LoadGeneratorAdminSerializer(serializers.ModelSerializer):
    base_url = serializers.ReadOnlyField()

    class Meta:
        model = LoadGenerator
        fields = [
            'id', 'pod_name', 'hostname', 'ip', 'port', 'base_url', 'status',
            'cpu_cores', 'memory_gb', 'max_vusers', 'jmeter_version',
            'orchestrator_type', 'transport', 'ssh_user', 'ssh_port', 'jmeter_home',
            'registered_at', 'last_heartbeat_at', 'released_at',
        ]
        # 身份/心跳由 agent 自注册维护，后台只调容量和 SSH 参数
        read_only_fields = [
            'id', 'pod_name', 'hostname', 'ip', 'port', 'base_url', 'status',
            'cpu_cores', 'memory_gb', 'jmeter_version', 'orchestrator_type', 'transport',
            'registered_at', 'last_heartbeat_at', 'released_at',
        ]

    def validate_max_vusers(self, v):
        if v < 1 or v > 5000:
            raise serializers.ValidationError('单台并发上限需在 1–5000 之间')
        return v


class LoadGeneratorAdminViewSet(viewsets.ModelViewSet):
    queryset = LoadGenerator.objects.all().order_by('pod_name')
    serializer_class = LoadGeneratorAdminSerializer
    pagination_class = None
    http_method_names = ['get', 'patch', 'delete', 'post', 'head', 'options']

    def create(self, request, *args, **kwargs):
        return Response({'detail': '压力机由 agent 自注册，不能手动新增'},
                        status=status.HTTP_405_METHOD_NOT_ALLOWED)

    def destroy(self, request, *args, **kwargs):
        lg = self.get_object()
        if lg.status == LoadGeneratorStatus.BUSY:
            return Response({'detail': '压力机正在执行压测，不能删除'},
                            status=status.HTTP_409_CONFLICT)
        return super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=['post'], url_path='purge-lost')
    def purge_lost(self, request):
        """一键清理失联（lost）记录：agent 重新起来会自动再注册。"""
        n, _ = LoadGenerator.objects.filter(status=LoadGeneratorStatus.LOST).delete()
        return Response({'deleted': n})


# ── 定时任务 ────────────────────────────────────────────────────────────

class TaskScheduleAdminSerializer(serializers.ModelSerializer):
    task_title = serializers.CharField(source='task.title', read_only=True)
    last_run_id = serializers.CharField(source='last_run.run_id', read_only=True, default=None)
    last_run_status = serializers.CharField(source='last_run.status', read_only=True, default=None)
    load_generators = serializers.PrimaryKeyRelatedField(
        many=True, queryset=LoadGenerator.objects.all(), required=False,
    )

    class Meta:
        model = TaskSchedule
        fields = [
            'id', 'name', 'task', 'task_title', 'schedule_type', 'run_at', 'cron',
            'load_generators', 'enabled', 'next_run_at', 'last_triggered_at',
            'last_run_id', 'last_run_status', 'last_error', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'next_run_at', 'last_triggered_at', 'last_error',
                            'created_at', 'updated_at']

    def validate_task(self, task):
        if not task.thread_groups_config:
            raise serializers.ValidationError('该任务还没完成 Step 2 配置，不能定时执行')
        return task

    def validate(self, attrs):
        attrs = super().validate(attrs)
        inst = self.instance
        st = attrs.get('schedule_type', getattr(inst, 'schedule_type', TaskScheduleType.ONCE))
        if st == TaskScheduleType.ONCE:
            run_at = attrs.get('run_at', getattr(inst, 'run_at', None))
            if not run_at:
                raise serializers.ValidationError({'run_at': '一次性任务必须填执行时间'})
        else:
            cron = (attrs.get('cron', getattr(inst, 'cron', '')) or '').strip()
            if not cron:
                raise serializers.ValidationError({'cron': '周期性任务必须填 cron 表达式'})
            from croniter import croniter  # noqa: PLC0415
            if not croniter.is_valid(cron):
                raise serializers.ValidationError({'cron': f'cron 表达式不合法：{cron}'})
            attrs['cron'] = cron
        return attrs


class TaskScheduleAdminViewSet(viewsets.ModelViewSet):
    queryset = TaskSchedule.objects.select_related('task', 'last_run').prefetch_related(
        'load_generators').all()
    serializer_class = TaskScheduleAdminSerializer
    pagination_class = None

    @action(detail=False, methods=['post'], url_path='preview-cron')
    def preview_cron(self, request):
        """cron 预览：返回接下来 5 次触发时间（Asia/Shanghai），表单实时校验用。"""
        import datetime as _dt  # noqa: PLC0415
        from zoneinfo import ZoneInfo  # noqa: PLC0415
        from croniter import croniter  # noqa: PLC0415
        cron = (request.data.get('cron') or '').strip()
        if not cron or not croniter.is_valid(cron):
            return Response({'valid': False, 'next': []})
        tz = ZoneInfo('Asia/Shanghai')
        it = croniter(cron, _dt.datetime.now(tz))
        return Response({'valid': True, 'next': [it.get_next(_dt.datetime).isoformat() for _ in range(5)]})


# ── 集成（单例配置）──────────────────────────────────────────────────────

class BackendListenerSerializer(serializers.ModelSerializer):
    class Meta:
        model = BackendListenerConfig
        fields = ['enabled', 'influxdb_url', 'classname', 'application', 'measurement', 'extra_args']

    def validate_extra_args(self, v):
        if not isinstance(v, dict):
            raise serializers.ValidationError('必须是 JSON 对象')
        return {str(k): str(val) for k, val in v.items()}


class PinpointSerializer(SecretMixin, serializers.ModelSerializer):
    secret_fields = ('auth_token',)
    auth_token = _secret_field()

    class Meta:
        model = PinpointConfig
        fields = ['enabled', 'base_url', 'auth_token', 'request_timeout_sec']


class ArthasSerializer(SecretMixin, serializers.ModelSerializer):
    secret_fields = ('password',)
    password = _secret_field()

    class Meta:
        model = ArthasConfig
        fields = ['enabled', 'http_base_url', 'ws_base_url', 'account', 'password',
                  'request_timeout_sec']


def _reset_pinpoint_cache():
    from .services import pinpoint as svc  # noqa: PLC0415
    svc.reset_client_cache()
    svc.reset_app_cache()


def _reset_arthas_cache():
    from .services import zapp as svc  # noqa: PLC0415
    svc.reset_config_cache()


_INTEGRATIONS = {
    'backend-listener': (BackendListenerConfig, BackendListenerSerializer, None),
    'pinpoint': (PinpointConfig, PinpointSerializer, _reset_pinpoint_cache),
    'arthas': (ArthasConfig, ArthasSerializer, _reset_arthas_cache),
}


@api_view(['GET', 'PUT', 'PATCH'])
def integration_config(request, key: str):
    if key not in _INTEGRATIONS:
        return Response({'detail': f'未知集成：{key}'}, status=status.HTTP_404_NOT_FOUND)
    model, ser_cls, after_save = _INTEGRATIONS[key]
    obj = model.get_config()
    if request.method == 'GET':
        return Response(ser_cls(obj).data)
    ser = ser_cls(obj, data=request.data, partial=True)
    ser.is_valid(raise_exception=True)
    ser.save()
    if after_save:
        try:
            after_save()   # 保存即生效：清进程内缓存（同 Django admin save_model 行为）
        except Exception:  # noqa: BLE001
            pass
    return Response(ser_cls(obj).data)


# ── 概览 ────────────────────────────────────────────────────────────────

@api_view(['GET'])
def settings_overview(request):
    lgs = LoadGenerator.objects.all()
    by_status = {s: 0 for s in LoadGeneratorStatus.values}
    capacity = 0
    for lg in lgs:
        by_status[lg.status] = by_status.get(lg.status, 0) + 1
        if lg.status in (LoadGeneratorStatus.IDLE, LoadGeneratorStatus.BUSY):
            capacity += lg.max_vusers
    bl = BackendListenerConfig.get_config()
    pp = PinpointConfig.get_config()
    ar = ArthasConfig.get_config()
    now = timezone.now()
    upcoming = (TaskSchedule.objects.filter(enabled=True, next_run_at__gte=now)
                .select_related('task').order_by('next_run_at')[:5])
    recent_runs = TaskRun.objects.select_related('task').order_by('-created_at')[:6]
    return Response({
        'load_generators': {'total': lgs.count(), 'by_status': by_status, 'online_capacity': capacity},
        'environments': Environment.objects.count(),
        'services': Service.objects.count(),
        'prometheus_sources': {
            'total': PrometheusDataSource.objects.count(),
            'enabled': PrometheusDataSource.objects.filter(enabled=True).count(),
        },
        'schedules': {
            'total': TaskSchedule.objects.count(),
            'enabled': TaskSchedule.objects.filter(enabled=True).count(),
            'upcoming': [
                {'id': s.id, 'name': s.name, 'task_title': s.task.title,
                 'next_run_at': s.next_run_at}
                for s in upcoming
            ],
        },
        'integrations': {
            'backend_listener': bl.enabled and bool(bl.influxdb_url),
            'pinpoint': pp.enabled and bool(pp.base_url),
            'arthas': ar.enabled,
        },
        'recent_runs': [
            {'run_id': r.run_id, 'task_id': r.task_id, 'task_title': r.task.title,
             'status': r.status, 'virtual_users': r.virtual_users, 'created_at': r.created_at}
            for r in recent_runs
        ],
    })
