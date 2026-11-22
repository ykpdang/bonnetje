{{- define "bonnetje.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "bonnetje.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "bonnetje.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
app.kubernetes.io/name: {{ include "bonnetje.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{/* Selector labels; the component is passed in as the second list element. */}}
{{- define "bonnetje.selectorLabels" -}}
{{- $root := index . 0 -}}
app.kubernetes.io/name: {{ include "bonnetje.name" $root }}
app.kubernetes.io/instance: {{ $root.Release.Name }}
app.kubernetes.io/component: {{ index . 1 }}
{{- end -}}

{{- define "bonnetje.image" -}}
{{- printf "%s:%s" .Values.image.repository (default .Chart.AppVersion .Values.image.tag) -}}
{{- end -}}

{{/* One environment variable read from the existing Secret; arguments: root, key. */}}
{{- define "bonnetje.secretEnv" -}}
- name: {{ index . 1 }}
  valueFrom:
    secretKeyRef:
      name: {{ required "existingSecret is required" (index . 0).Values.existingSecret }}
      key: {{ index . 1 }}
{{- end -}}

{{/* Like bonnetje.secretEnv, for a key the Secret may leave out; arguments: root, key. */}}
{{- define "bonnetje.optionalSecretEnv" -}}
- name: {{ index . 1 }}
  valueFrom:
    secretKeyRef:
      name: {{ required "existingSecret is required" (index . 0).Values.existingSecret }}
      key: {{ index . 1 }}
      optional: true
{{- end -}}

{{/* Settings shared by every pod. The Secret keys are listed per role by each template.
     Unset and empty settings are left out; false and 0 are passed on. */}}
{{- define "bonnetje.configEnv" -}}
{{- $_ := required "config.PUBLIC_URL is required" .Values.config.PUBLIC_URL }}
{{- range $key, $value := .Values.config }}
{{- if and (not (kindIs "invalid" $value)) (ne (toString $value) "") }}
- name: BONNETJE_{{ $key }}
  value: {{ $value | toString | quote }}
{{- end }}
{{- end }}
{{- end -}}

{{/* Environment of the api and the worker. They never get the owner's database URL. */}}
{{- define "bonnetje.appEnv" -}}
{{ include "bonnetje.configEnv" . }}
{{ include "bonnetje.secretEnv" (list . "BONNETJE_DATABASE_URL") }}
{{ include "bonnetje.secretEnv" (list . "BONNETJE_SESSION_SECRET") }}
{{ include "bonnetje.secretEnv" (list . "BONNETJE_TOKEN_ENCRYPTION_KEY") }}
{{ include "bonnetje.optionalSecretEnv" (list . "BONNETJE_OIDC_CLIENT_SECRET") }}
{{ include "bonnetje.optionalSecretEnv" (list . "BONNETJE_SETUP_TOKEN") }}
{{- end -}}

{{- define "bonnetje.pullSecrets" -}}
{{- with .Values.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}
