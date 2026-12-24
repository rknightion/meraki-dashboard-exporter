{{/*
Validate that exactly one of meraki.apiKey or meraki.existingSecret is provided.
This template is called from each resource template to ensure validation runs.
*/}}
{{- define "meraki-dashboard-exporter.validateApiKey" -}}
{{- if and .Values.meraki.apiKey .Values.meraki.existingSecret }}
{{- fail "Only one of meraki.apiKey or meraki.existingSecret may be set, not both." }}
{{- end }}

{{- if not (or .Values.meraki.apiKey .Values.meraki.existingSecret) }}
{{- fail "One of meraki.apiKey or meraki.existingSecret must be set." }}
{{- end }}
{{- end }}

{{/*
The pod must outlive one logical API fetch plus a fixed shutdown-drain margin.
The config value is chart-managed so this relationship is render-time verifiable.
*/}}
{{- define "meraki-dashboard-exporter.validateShutdownGrace" -}}
{{/* >>> BEGIN generated shutdown validation default (scripts/generate_helm_config.py) >>> */}}
{{- $deadline := int (default 120 .Values.config.apiPerFetchDeadlineSeconds) -}}
{{/* <<< END generated shutdown validation default <<< */}}
{{- $minimumGrace := add $deadline 30 -}}
{{- if lt (int .Values.terminationGracePeriodSeconds) $minimumGrace }}
{{- fail (printf "terminationGracePeriodSeconds must be at least config.apiPerFetchDeadlineSeconds + 30 (%d); got %d" $minimumGrace (int .Values.terminationGracePeriodSeconds)) }}
{{- end }}
{{- range .Values.extraEnv }}
{{- $envName := upper (toString .name) }}
{{- if eq $envName "MERAKI_EXPORTER_API__PER_FETCH_DEADLINE_SECONDS" }}
{{- fail "extraEnv may not set MERAKI_EXPORTER_API__PER_FETCH_DEADLINE_SECONDS; use config.apiPerFetchDeadlineSeconds so termination grace is validated." }}
{{- end }}
{{- if eq $envName "MERAKI_EXPORTER_API__PER_FETCH_DEADLINE_SECONDS_FILE" }}
{{- fail "extraEnv may not set MERAKI_EXPORTER_API__PER_FETCH_DEADLINE_SECONDS_FILE; use config.apiPerFetchDeadlineSeconds so termination grace is validated." }}
{{- end }}
{{- if eq $envName "MERAKI_EXPORTER_SERVER__PORT" }}
{{- fail "extraEnv may not set MERAKI_EXPORTER_SERVER__PORT; use service.port so the listener, Service, and probes stay aligned." }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Reject extraVolumes/extraVolumeMounts entries that collide with the chart-managed
tmp emptyDir volume mounted at /tmp for the read-only root filesystem.
*/}}
{{- define "meraki-dashboard-exporter.validateExtraVolumes" -}}
{{- range .Values.extraVolumes }}
{{- if eq (toString (.name | default "")) "tmp" }}
{{- fail "extraVolumes may not define a volume named \"tmp\"; the chart reserves \"tmp\" for the /tmp emptyDir." }}
{{- end }}
{{- end }}
{{- range .Values.extraVolumeMounts }}
{{- $mountPath := regexReplaceAll "/+$" (toString (.mountPath | default "")) "" }}
{{- if eq $mountPath "/tmp" }}
{{- fail (printf "extraVolumeMounts may not mount at %q; the chart reserves /tmp for its emptyDir." .mountPath) }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Validate that each enabled OTLP channel resolves an endpoint. Logs and metrics
may use their dedicated endpoint or inherit config.otelEndpoint. This mirrors
OTelSettings.validate_endpoint in core/config_models.py, which raises at
application startup on the same condition -- failing here instead means a
misconfiguration is caught at `helm install`/`helm template` time rather than
surfacing as a CrashLoopBackOff.
*/}}
{{- define "meraki-dashboard-exporter.validateOtel" -}}
{{- $tracingEnabled := eq (.Values.config.otelEnabled | toString) "true" -}}
{{- $logsEnabled := eq (.Values.config.otelLogsEnabled | toString) "true" -}}
{{- $metricsEnabled := eq (.Values.config.otelMetricsEnabled | toString) "true" -}}
{{- if and $tracingEnabled (not .Values.config.otelEndpoint) }}
{{- fail "config.otelEndpoint must be set when config.otelEnabled is true." }}
{{- end }}
{{- if and $logsEnabled (not (or .Values.config.otelLogsEndpoint .Values.config.otelEndpoint)) }}
{{- fail "config.otelLogsEndpoint or config.otelEndpoint must be set when config.otelLogsEnabled is true." }}
{{- end }}
{{- if and $metricsEnabled (not (or .Values.config.otelMetricsEndpoint .Values.config.otelEndpoint)) }}
{{- fail "config.otelMetricsEndpoint or config.otelEndpoint must be set when config.otelMetricsEnabled is true." }}
{{- end }}
{{- end }}
