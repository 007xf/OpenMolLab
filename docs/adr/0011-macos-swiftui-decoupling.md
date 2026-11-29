# ADR-0011: Decouple macOS SwiftUI Monoliths and Unify Support Helpers

- **Status**: Accepted (Round 5)
- **Context**:
  - `apps/macos/main.swift` (1,120 LOC) mixed four distinct concerns: shared JSON/bundle/error utilities, `Client` HTTP transport & workspace state (455 LOC), `Workspace` SwiftUI views (280 LOC), a dead unused `SequenceMap` view (69 LOC, superseded by `InteractiveSequenceMap` in `SequenceViewer.swift`), and the `Desktop` AppKit lifecycle & native smoke runner (290 LOC).
  - `apps/macos/DesignStudio.swift` (990 LOC) combined `StudioTab`, `DesignStudioState`, shell UI, `VirtualGelView`, all 8 workflow tabs, and 18 API call helpers in one file.
  - Both `Conversion.swift` (`runKey`) and `Measurements.swift` (`evidenceKey`) defined identical private `Dictionary where Key == String, Value == Any` extensions returning `self["id"] as? String ?? ""`.
  - Xcode Command Line Tools (`swiftc` without full Xcode) fails to compile `@State` macro plugins; zero `@State` usage must be enforced automatically alongside `build.sh` Swift file parity.
- **Options Considered**:
  1. **Option A (Chosen)**:
     - Delete dead `SequenceMap` (69 LOC, 0 callers).
     - Extract `Support.swift` (shared `Object`, `str`, `num`, `items`, `pretty`, `appPython`, `AppError`, and canonical `Dictionary.idKey`), replacing both duplicate private `Dictionary` extensions.
     - Split `main.swift` cleanly by responsibility into `Client.swift` (transport + workspace state), `WorkspaceView.swift` (`Workspace` view), and `main.swift` (`Desktop` lifecycle + smoke runner + top-level app bootstrap).
     - Split `DesignStudio.swift` cleanly into `DesignStudio.swift` (state, shell, core thermo/PCR + ORF/digest tabs, `VirtualGelView`) and `DesignStudioTabs.swift` (`extension DesignStudioView` owning the 6 specialized workflow tabs + API helpers).
     - Update `apps/macos/build.sh` and `tools/build-source-archive.py`, and add `@pytest.mark.contract` checks in `test_architecture.py` verifying 100% Swift file parity in `build.sh` and zero `@State` macro usage.
  2. **Option B (Rejected)**: Split `Client` into 5 micro-files and `DesignStudio` into 8 separate view structs + 8 sub-state classes. Fails the Deletion Test: fragments closely coupled state mutations and multiplies `@ObservedObject` wiring without removing real complexity.
- **Consequences**:
  - Every macOS Swift file has a single clear owner and manageable size (~30–615 LOC), allowing parallel multi-agent edits across `Client`, `WorkspaceView`, `DesignStudio`, and `DesignStudioTabs` without merge conflicts.
  - Both `build.sh` Swift list completeness and Xcode CLT `@State` safety are machine-enforced in CI (`test_architecture.py`).
