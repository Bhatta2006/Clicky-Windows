namespace Clicky.Vision;

/// <summary>
/// One interactable element extracted from the Windows UI Automation tree.
/// Bounds are in physical screen pixels (matches WinForms Screen.Bounds coords).
/// </summary>
public sealed record UiaElement(
    int Id,
    string ControlType,   // e.g. "Button", "Edit", "Link"
    string Name,          // display name / label from UIA
    System.Windows.Rect Bounds); // physical screen rect
