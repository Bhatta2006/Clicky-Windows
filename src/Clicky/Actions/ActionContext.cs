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

    public (double X, double Y)? ToPhysical(int x, int y, int? screen) =>
        CoordinateMapper.ToPhysical(x, y, screen, Screens);

    public (double X, double Y, double W, double H)? RectToPhysical(int x, int y, int w, int h, int? screen) =>
        CoordinateMapper.RectToPhysical(x, y, w, h, screen, Screens);
}
