param([switch]$ProbeOnly, [int]$IntervalMs = 20, [double]$DurationSeconds = 0)
# Run with Windows PowerShell 5.1: PowerShell 7 does not project these WinRT APIs.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
function Emit($value) { [Console]::WriteLine(($value | ConvertTo-Json -Depth 5 -Compress)) }
$accel = $null; $gyro = $null; $light = $null
try {
    $accel = [Windows.Devices.Sensors.Accelerometer,Windows,ContentType=WindowsRuntime]::GetDefault()
    $gyro = [Windows.Devices.Sensors.Gyrometer,Windows,ContentType=WindowsRuntime]::GetDefault()
    $light = [Windows.Devices.Sensors.LightSensor,Windows,ContentType=WindowsRuntime]::GetDefault()
    $ready = ($null -ne $accel -and $null -ne $gyro)
    $reason = if ($ready) { 'ready' } else { 'missing_motion_sensors' }
    if ($ready -and ($accel.MinimumReportInterval -gt $IntervalMs -or $gyro.MinimumReportInterval -gt $IntervalMs)) {
        $ready = $false; $reason = 'sensor_rate_below_50hz'
    }
    Emit ([ordered]@{kind='status';ready=$ready;reason=$reason;accelerometer=($null -ne $accel);
        gyrometer=($null -ne $gyro);light=($null -ne $light);interval_ms=$IntervalMs;
        accel_minimum_ms=$(if($accel){$accel.MinimumReportInterval}else{$null});
        gyro_minimum_ms=$(if($gyro){$gyro.MinimumReportInterval}else{$null})})
    if ($ProbeOnly) { exit 0 }
    if ($IntervalMs -ne 20) { throw 'The model requires a 20 ms (50 Hz) input interval.' }
    if ($ready) { $accel.ReportInterval = 20; $gyro.ReportInterval = 20 }
    if ($light) { $light.ReportInterval = [Math]::Max(200, $light.MinimumReportInterval) }
    $clock = [Diagnostics.Stopwatch]::StartNew(); $next = 0.0; $nextLight = 0.0
    $lastA = -1L; $lastG = -1L
    while ($DurationSeconds -le 0 -or $clock.Elapsed.TotalSeconds -lt $DurationSeconds) {
        $now = $clock.Elapsed.TotalSeconds
        if ($ready) {
            $ar = $accel.GetCurrentReading(); $gr = $gyro.GetCurrentReading()
            if ($null -ne $ar -and $null -ne $gr) {
                $at = $ar.Timestamp.ToUnixTimeMilliseconds(); $gt = $gr.Timestamp.ToUnixTimeMilliseconds()
                $wall = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
                if ($at -ne $lastA -and $gt -ne $lastG -and [Math]::Abs($at-$gt) -le 40 -and
                    $wall-$at -le 60 -and $wall-$gt -le 60) {
                    # Acceleration includes gravity, in g. WinRT angular velocity is deg/s;
                    # the trained model expects rad/s. Do not replace absent axes with zero.
                    $rad = [Math]::PI / 180.0
                    Emit @{kind='sample';time_s=$now;axes=@($ar.AccelerationX,$ar.AccelerationY,$ar.AccelerationZ,
                        ($gr.AngularVelocityX*$rad),($gr.AngularVelocityY*$rad),($gr.AngularVelocityZ*$rad))}
                    $lastA = $at; $lastG = $gt
                }
            }
        }
        if ($light -and $now -ge $nextLight) {
            $lr = $light.GetCurrentReading()
            if ($lr) { Emit @{kind='light';lux=$lr.IlluminanceInLux} }
            $nextLight = $now + 0.2
        }
        $next += $IntervalMs / 1000.0
        $delay = $next - $clock.Elapsed.TotalSeconds
        if ($delay -gt 0) { [Threading.Thread]::Sleep([int]($delay*1000)) }
        elseif ($delay -lt -0.06) { $next = $clock.Elapsed.TotalSeconds }
    }
} catch {
    Emit @{kind='error';message=$_.Exception.Message}
    exit 1
} finally {
    if ($accel) { $accel.ReportInterval = 0 }
    if ($gyro) { $gyro.ReportInterval = 0 }
    if ($light) { $light.ReportInterval = 0 }
}
