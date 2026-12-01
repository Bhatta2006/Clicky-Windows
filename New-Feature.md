# Feature Implementation Prompt — Interactive User Visual Grounding ("Point & Ask")

## Context

You are working on **Clicky for Windows**, a native C#/.NET WPF AI desktop companion.

Before writing any code:

* Read the repository completely.
* Understand the current architecture.
* Reuse existing abstractions whenever possible.
* Do NOT introduce duplicate implementations.
* Preserve the existing interaction pipeline.
* Produce production-quality code.

The repository already contains:

* Push-to-talk voice interaction
* Multi-monitor screenshot capture
* UI Automation grounding
* ReAct agent loop
* Overlay system
* Drawing primitives
* Mouse control
* Vision LLM integration

This feature should integrate naturally into the current architecture instead of becoming a standalone subsystem.

---

# Feature Name

Interactive User Visual Grounding

(or)

Point & Ask Mode

---

# Problem

Currently Clicky captures screenshots and reasons about the entire screen.

However, users often want to ask:

"What is this?"

"What does this icon do?"

"Explain this graph."

"What does this error mean?"

"What is written here?"

without the model reasoning over the whole display.

The user should be able to explicitly indicate **one specific visual region** while speaking.

The region becomes the primary grounding signal for the LLM.

---

# Desired UX

Example 1

User presses Ctrl+Alt.

Clicky starts listening.

While talking, the user circles a car on the screen.

User says

"What is this?"

Clicky should answer

"This is a Tesla Model 3..."

NOT describe the rest of the screen.

---

Example 2

User circles an error dialog.

"What does this error mean?"

Clicky only explains the dialog.

---

Example 3

User circles a graph.

"Explain this chart."

Only the chart should be analyzed.

---

Example 4

User circles a button.

"What happens if I click this?"

Clicky reasons only about that button.

---

# Core Idea

The mouse should become a temporary pointing tool during Push-To-Talk.

Instead of using coordinates only for actions,

the user should be able to create a visual reference.

This reference becomes part of the LLM context.

---

# High-Level Flow

User presses Push-To-Talk

↓

Recording starts

↓

User can freely move mouse

↓

Holding Left Mouse Button begins annotation

↓

Dragging creates one of:

* freehand circle
* lasso
* ellipse
* rectangle

(choose whichever integrates best with the existing overlay)

↓

Overlay displays live annotation

↓

User releases mouse

↓

Continue speaking

↓

Push-To-Talk released

↓

Screen captured

↓

The annotation coordinates are extracted

↓

The selected region is cropped

↓

The full screenshot is also preserved

↓

The LLM receives BOTH

* full screenshot
* cropped selected region

plus explicit grounding instructions

↓

LLM answers only about the selected region.

---

# Requirements

## 1. Live Overlay

Reuse existing OverlayController.

Do NOT build another overlay system.

The selection should render at 60 FPS.

Should feel instantaneous.

---

## 2. Selection Geometry

Support:

minimum:

* rectangle

preferred:

* freehand lasso

best:

* freehand stroke converted into polygon

Store

* screen coordinates
* virtual desktop coordinates
* monitor
* DPI

---

## 3. Screen Capture

Existing screen capture captures every monitor.

Extend it to additionally produce

FocusedRegion

containing

* cropped bitmap
* bounding rectangle
* original coordinates
* monitor id

Do not duplicate screenshot capture.

Reuse existing buffers.

---

## 4. LLM Prompt Changes

Current prompt likely contains

Entire Screenshot

UIA Manifest

History

etc.

Extend it with

---

User explicitly highlighted a region.

Treat this region as the primary visual grounding.

Only answer about this region unless the user explicitly asks about something outside it.

The cropped image corresponds exactly to the highlighted object.

Use the full screenshot only for surrounding context.

---

This instruction should dramatically reduce hallucinations involving unrelated UI.

---

## 5. Multi-Image Prompt

Instead of sending

Image #1

Send

Image 1

Entire desktop

Image 2

Highlighted crop

Image 3 (optional)

Mask visualization

depending on provider support.

---

## 6. Coordinate Metadata

Pass

Bounding rectangle

Center point

Width

Height

Monitor

Relative position

This allows future action planning.

---

## 7. Future Compatibility

The implementation should be generic enough to support

Future:

Point here and click

Move this

Drag this

Resize this

Read only this

OCR only this

Explain this image

Translate only this region

Do NOT hardcode the feature around Q&A.

---

# Architecture Requirements

Do NOT implement everything inside CompanionManager.

Instead identify appropriate responsibilities.

Possible additions

SelectionManager

UserSelection

FocusedRegion

OverlaySelectionRenderer

SelectionCapture

GroundingContext

or similar abstractions.

Keep the architecture modular.

---

# Pipeline Changes

Current

Voice

↓

Screenshot

↓

UIA

↓

LLM

↓

Actions

New

Voice

↓

Interactive Selection

↓

Screenshot

↓

Crop

↓

Grounding Metadata

↓

LLM

↓

Actions

---

# Performance Requirements

The feature should add almost zero idle overhead.

No additional capture unless the user actually draws.

Cropping should avoid recompressing the entire image.

Avoid unnecessary bitmap allocations.

No memory leaks.

---

# Edge Cases

User doesn't draw

→ existing behavior

Tiny accidental click

→ ignore

Selection outside monitor

→ clamp

Multiple monitors

→ supported

Drawing across monitors

→ handled correctly

User cancels

→ discard

Escape

→ clear selection

Very large region

→ still valid

---

# UI Requirements

Selection should feel similar to

macOS screenshot tool

Figma selection

PowerToys Screen Ruler

Windows Snipping Tool

Provide

semi-transparent fill

visible outline

live feedback

cancel animation

clear after request finishes

---

# Backward Compatibility

Existing voice interaction must continue to function unchanged.

Existing actions must continue working.

Existing drawing overlay must remain functional.

---

# Deliverables

Produce the following before writing implementation code.

1. PRD.md

including

* motivation
* UX
* architecture
* interaction flow
* API changes
* class diagram
* sequence diagram
* edge cases

2. Architecture Proposal

Describe

new classes

modified classes

removed code

reuse opportunities

3. File Change List

List every file requiring modification.

Explain why.

4. Implementation Plan

Break implementation into logical phases.

5. Production Code

Implement incrementally.

6. Validation

Describe manual testing.

Include

multi-monitor

high DPI

drag speed

cancel

performance

different LLM providers

7. Documentation

Update comments and developer documentation.

---

# Coding Standards

* Reuse existing services.
* Avoid duplicate code.
* Follow repository conventions.
* Keep methods small.
* Prefer composition over inheritance.
* Avoid global state.
* Make feature provider-agnostic.
* Write maintainable production-quality code.

The objective is for this feature to feel like it was part of Clicky from the beginning rather than added later.
