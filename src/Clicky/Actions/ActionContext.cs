using Clicky.Overlay;
using Clicky.Vision;

namespace Clicky.Actions;

/// <summary>
/// Everything an <see cref="IAction"/> needs to execute: the screenshots that
/// were sent to the model (for coordinate mapping), the overlay (for highlight/
/// draw), and a UI marshaller. Coordinate helpers convert model pixel space to
/// physical desktop space.
/// </summary>
public sealed class ActionContext
{
    public required IReadOnlyList<CapturedScreen> Screens { get; init; }
    public required OverlayController? Overlay { get; init; }
    public required Action<Action> OnUi { get; init; }

    /// <summary>
    /// Maps UIA element IDs to their physical center coordinates (set when
    /// UIA elements were found for this iteration; null in fallback/grid mode).
    /// Used by [CLICKID:n] and friends to resolve element numbers to screen positions.
    /// </summary>
    public IReadOnlyDictionary<int, (double X, double Y)>? ElementMap { get; init; }

    /// <summary>
    /// Hands a long/complex job to the background agent fleet (see [BG:...]).
    /// Returns the created task's title. Null when background delegation is unavailable.
    /// </summary>
    public Func<string, string>? StartBackgroundTask { get; init; }

    public (double X, double Y)? ToPhysical(int x, int y, int? screen) =>
        CoordinateMapper.ToPhysical(x, y, screen, Screens);

    public (double X, double Y, double W, double H)? RectToPhysical(int x, int y, int w, int h, int? screen) =>
        CoordinateMapper.RectToPhysical(x, y, w, h, screen, Screens);
}
