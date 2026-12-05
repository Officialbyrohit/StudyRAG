# Strict User-Requested Scope Rule

## 1. Only Touch What the User Explicitly Requested
- **Strict Action Scope**: Perform any change, edit, delete, organize, rename, refactor, or other operation **ONLY** on the exact files, sections, UI elements, functions, configurations, or lines explicitly stated by the user.
- **Do Not Touch Anything Else**: Never modify, delete, organize, format, or "clean up" any other part of the project unless the user specifically instructs you to do so.

## 2. Keep Everything Else Identical for Every Prompt or Command
- **Zero Side Changes**: On every prompt or command, **all existing code, UI, styles, classes, configurations, prompts, behaviors, and files must remain completely unchanged** except the exact target the user asked to change.
- **No Unsolicited Edits or Assumptions**: If a related adjustment seems necessary or beneficial, do **NOT** make the change automatically — ask the user first and wait for approval.

## 3. Confirm Whenever Confused About Requirements
- **Ask Before Assuming**: For every prompt or command, whenever you are confused or unsure about any part of the user's requirements, scope, design, or expected behavior, always confirm and ask the user first before taking action.

## 4. Break Bigger Tasks Into Smaller Steps
- **Step-by-Step Execution**: Always break larger or multi-part tasks down into smaller, well-scoped steps so each piece is accurate, clean, and thoroughly verified.

## 5. Always Check the Rules Checklist on Every Prompt
- **Mandatory Rules Review**: On every prompt or command, always check this full rules checklist (only touch what was requested, keep everything else identical, ask/confirm whenever confused, and break bigger tasks into smaller steps) before acting and before finalizing.
