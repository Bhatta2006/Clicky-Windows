namespace Clicky.Vision;

/// <summary>
/// A <see cref="UserSelection"/> captured as an actual cropped JPEG of the screen, ready to
/// attach to the vision model as a second image. Produced fresh each iteration by
/// <see cref="GroundingContext.Capture"/> so it stays in lockstep with the full screenshots.
/// </summary>
public sealed record FocusedRegion(byte[] Jpeg, int Width, int Height, UserSelection Selection)
{
    /// <summary>Strong, unambiguous label sent next to the crop so the model knows this image
    /// IS the highlighted object — not just another screenshot.</summary>
    public string BuildLabel() =>
        $"FOCUSED REGION — this cropped image ({Width}x{Height}px) is exactly the area the user " +
        "circled on screen. it is the PRIMARY subject of their request; answer about this.";

    /// <summary>One-line coordinate metadata for the observation text, so the model (and future
    /// action planning) knows where the region sits in physical screen space.</summary>
    public string BuildMetadata()
    {
        var b = Selection.Bounds;
        return $"highlighted region: screen {Selection.ScreenNumber}, " +
               $"bounding box ({b.Left},{b.Top})-({b.Right},{b.Bottom}), " +
               $"center ({Selection.Center.X},{Selection.Center.Y}), " +
               $"{b.Width}x{b.Height} px, {Selection.RelativePosition} area.";
    }
}
