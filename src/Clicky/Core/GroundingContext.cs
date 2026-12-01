using Clicky.Vision;

namespace Clicky.Core;

/// <summary>
/// The "Point &amp; Ask" grounding signal for one interaction: the region the user circled, plus the
/// ability to crop it fresh each agent iteration. Passed (optionally) into <c>AgentLoop.RunAsync</c>;
/// null means a normal full-screen turn. Kept deliberately generic — it is not Q&amp;A-specific, so future
/// actions (click-this, OCR-this, translate-this) can consume the same <see cref="UserSelection"/>.
/// </summary>
public sealed class GroundingContext
{
    public UserSelection Selection { get; }

    public GroundingContext(UserSelection selection) => Selection = selection;

    /// <summary>Crop the selected region from the live screen, in lockstep with the freshly
    /// captured full screenshots, so the focused image never goes stale across iterations.</summary>
    public FocusedRegion Capture()
    {
        var (jpeg, w, h) = ScreenCapture.CaptureRegion(Selection.Bounds);
        return new FocusedRegion(jpeg, w, h, Selection);
    }
}
