using System.Diagnostics;
using SharpGen.Runtime;
using Vortice.Direct3D;
using Vortice.Direct3D11;
using Vortice.DXGI;
using Clicky.Core;
using WinForms = System.Windows.Forms;

namespace Clicky.Vision;

/// <summary>
/// Uses the DXGI Desktop Duplication API to detect when the screen has stopped
/// changing ("settled") after an agent action, replacing the hard 400 ms sleep
/// with an adaptive wait that fires as soon as the UI goes quiet.
///
/// Singleton / lazy-init: the D3D11 device is created on first use and reused
/// for the lifetime of the process. The IDXGIOutputDuplication is tied to the
/// cursor's screen and is re-created whenever it becomes invalid (full-screen app
/// launch, UAC prompt, screen mode change, device lost, etc.).
///
/// Fallback: any unrecoverable DXGI error sets _permanentFailure.  All subsequent
/// calls then just sleep for the requested duration, matching the old Task.Delay.
///
/// Phase 3: ResetChangeDetection() is called before each settle wait; HasScreenChanged()
/// is read after settle and injects a warning into the observation if the action had no
/// visible effect — letting the LLM recover from missed clicks.
/// </summary>
public static class DxgiChangeDetector
{
    // ── DXGI HRESULT codes ───────────────────────────────────────────────────
    private const int DxgiWaitTimeout   = unchecked((int)0x887A0027);
    private const int DxgiAccessLost    = unchecked((int)0x887A0026);
    private const int DxgiDeviceRemoved = unchecked((int)0x887A0005);

    // ── Singleton state (guarded by _lock) ──────────────────────────────────
    private static readonly object _lock = new();
    private static ID3D11Device?          _device;
    private static IDXGIOutputDuplication? _dupl;
    private static bool                    _permanentFailure;

    // ── Change-tracking for no-effect warning (volatile — written on pool thread, read on any) ──
    private static volatile bool _changedSinceReset;

    // ── Public API ───────────────────────────────────────────────────────────

    /// <summary>
    /// Wait until the screen has been idle for <paramref name="idleMs"/> ms,
    /// or until <paramref name="maxMs"/> ms have elapsed (fallback).
    /// Runs on a background thread — safe to await from the agent loop.
    /// </summary>
    public static Task WaitForSettleAsync(
        CancellationToken ct,
        int idleMs = 80,
        int maxMs  = 450) =>
        Task.Run(() => SettleLoop(ct, idleMs, maxMs), ct);

    /// <summary>
    /// Call immediately BEFORE executing an action.
    /// Clears the "screen changed" flag so HasScreenChanged() reflects only
    /// what happened during and after this specific action.
    /// </summary>
    public static void ResetChangeDetection() => _changedSinceReset = false;

    /// <summary>
    /// Returns true if dirty rects were detected since the last ResetChangeDetection() call,
    /// or if DXGI is unavailable (optimistic fallback — never warn when detection is broken).
    /// </summary>
    public static bool HasScreenChanged() => _permanentFailure || _changedSinceReset;

    // ── Core settle loop (runs on pool thread) ───────────────────────────────

    private static void SettleLoop(CancellationToken ct, int idleMs, int maxMs)
    {
        var totalSw = Stopwatch.StartNew();
        var idleSw  = Stopwatch.StartNew();

        while (true)
        {
            if (ct.IsCancellationRequested) break;
            if (totalSw.ElapsedMilliseconds >= maxMs) break;
            if (idleSw.ElapsedMilliseconds  >= idleMs) break; // settled!

            bool dirty = PollOnce(pollMs: 50);
            if (dirty) idleSw.Restart();
        }

        long settledAt = totalSw.ElapsedMilliseconds;
        Log.Info($"[DXGI] settled in {settledAt} ms (idle={idleMs}, max={maxMs})");
    }

    // ── Single DXGI frame poll (blocks at most pollMs ms) ────────────────────

    private static bool PollOnce(int pollMs)
    {
        lock (_lock)
        {
            // Permanent failure or init problem → sleep and report no change.
            if (_permanentFailure || !TryEnsure())
            {
                System.Threading.Thread.Sleep(pollMs);
                return false;
            }

            Result hr = _dupl!.AcquireNextFrame((uint)pollMs, out OutduplFrameInfo info, out IDXGIResource? resource);

            // Screen mode changed or DWM restarted → recreate output duplication.
            if (hr.Code == DxgiAccessLost)
            {
                Log.Info("[DXGI] access lost — will recreate output duplication");
                DisposeOutput();
                return false;
            }

            // GPU was removed / driver reset → recreate everything.
            if (hr.Code == DxgiDeviceRemoved)
            {
                Log.Info("[DXGI] device removed — will recreate device + duplication");
                DisposeAll();
                return false;
            }

            // Timeout: no new frame during the poll window → screen is idle.
            if (hr.Code == DxgiWaitTimeout) return false;

            // Any other failure (DXGI_ERROR_INVALID_CALL, etc.) — don't mark permanent,
            // just skip this poll; the next iteration will try again.
            if (hr.Failure)
            {
                Log.Info($"[DXGI] AcquireNextFrame error 0x{hr.Code:X8} — skipping poll");
                return false;
            }

            // Success: check if the desktop actually rendered new content.
            bool dirty = info.LastPresentTime != 0;
            resource?.Dispose();
            _dupl!.ReleaseFrame();

            if (dirty) _changedSinceReset = true;
            return dirty;
        }
    }

    // ── Lazy initialisation (called inside _lock) ─────────────────────────────

    private static bool TryEnsure()
    {
        if (_dupl != null) return true;
        if (_permanentFailure) return false;

        try
        {
            _device ??= CreateDevice();
            if (_device == null)
            {
                _permanentFailure = true;
                return false;
            }

            _dupl = CreateDuplication(_device);
            if (_dupl == null)
            {
                // Transient failure (e.g. desktop switching) — don't permanently disable.
                return false;
            }

            Log.Info("[DXGI] output duplication ready");
            return true;
        }
        catch (Exception ex)
        {
            Log.Error("[DXGI] init failed permanently", ex);
            _permanentFailure = true;
            return false;
        }
    }

    private static ID3D11Device? CreateDevice()
    {
        try
        {
            DXGI.CreateDXGIFactory1(out IDXGIFactory1? factory).CheckError();
            using (factory)
            {
                factory!.EnumAdapters1(0, out IDXGIAdapter1? adapter).CheckError();
                using (adapter)
                {
                    D3D11.D3D11CreateDevice(
                        adapter,
                        DriverType.Unknown,
                        DeviceCreationFlags.None,
                        new[] { FeatureLevel.Level_11_0, FeatureLevel.Level_10_0 },
                        out ID3D11Device? device,
                        out _,
                        out ID3D11DeviceContext? ctx).CheckError();
                    ctx?.Dispose();
                    Log.Info("[DXGI] D3D11 device created");
                    return device;
                }
            }
        }
        catch (Exception ex)
        {
            Log.Error("[DXGI] D3D11 device creation failed", ex);
            return null;
        }
    }

    private static IDXGIOutputDuplication? CreateDuplication(ID3D11Device device)
    {
        try
        {
            using IDXGIDevice  dxgiDevice = device.QueryInterface<IDXGIDevice>();
            using IDXGIAdapter adapter    = dxgiDevice.GetParent<IDXGIAdapter>();

            var cursor = WinForms.Cursor.Position;
            using IDXGIOutput? targetOutput = FindOutputContainingPoint(adapter, cursor.X, cursor.Y);
            if (targetOutput == null) return null;

            using IDXGIOutput1 output1 = targetOutput.QueryInterface<IDXGIOutput1>();
            return output1.DuplicateOutput(device);
        }
        catch (Exception ex)
        {
            Log.Info($"[DXGI] DuplicateOutput failed ({ex.Message}) — will retry later");
            return null;
        }
    }

    /// <summary>
    /// Walk the adapter's outputs and return the one whose desktop rectangle
    /// contains (px, py). Falls back to output 0 when no exact match.
    /// Caller disposes the returned object.
    /// </summary>
    private static IDXGIOutput? FindOutputContainingPoint(IDXGIAdapter adapter, int px, int py)
    {
        IDXGIOutput? fallback = null;

        for (int i = 0; i < 8; i++)
        {
            if (adapter.EnumOutputs((uint)i, out IDXGIOutput output).Failure) break;

            var rect = output.Description.DesktopCoordinates;
            if (px >= rect.Left && px < rect.Right && py >= rect.Top && py < rect.Bottom)
            {
                fallback?.Dispose();
                return output;  // exact match — caller owns it
            }

            if (i == 0) fallback = output;  // keep output 0 as fallback
            else        output.Dispose();
        }

        return fallback; // may be null if adapter has no outputs
    }

    // ── Disposal helpers (called inside _lock) ────────────────────────────────

    private static void DisposeOutput()
    {
        _dupl?.Dispose();
        _dupl = null;
    }

    private static void DisposeAll()
    {
        _dupl?.Dispose();    _dupl   = null;
        _device?.Dispose();  _device = null;
    }
}
