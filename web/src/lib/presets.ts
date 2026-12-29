import type { FormValues } from "./validation";

/**
 * Ready-made answers for the three "how do I test this repository?" fields.
 *
 * Only setups that the project has actually run are offered as one-click presets (see README,
 * "Repositories that need dependencies or another language"). Anything else is described in
 * ``OTHER_STACKS`` as guidance, never filled in for the user: a command that looks right but fails
 * in the sandbox would waste their time. The sandbox runs the tests with no internet, which is why
 * dependencies have to be installed first, into the repository folder, in a separate step.
 */

export type TestingFields = Pick<FormValues, "testCommand" | "sandboxImage" | "setupCommand">;

export interface Preset extends TestingFields {
  id: string;
  /** What the dropdown shows. */
  label: string;
  /** One sentence: when to pick this. */
  when: string;
  /** What the server must allow for this to work. Empty when it works out of the box. */
  needs: string[];
  /** A warning to show with the preset, if choosing it has a cost the user should know about. */
  caution?: string;
}

export const PRESETS: readonly Preset[] = [
  {
    id: "python",
    label: "Python project (pytest)",
    when: "Your repository is Python and its tests use pytest and only Python's built-in libraries.",
    testCommand: "pytest",
    sandboxImage: "",
    setupCommand: "",
    needs: [],
  },
  {
    id: "python-packages",
    label: "Python with extra packages (requirements.txt)",
    when: "Your repository is Python and its tests import packages listed in requirements.txt.",
    testCommand: "env PYTHONPATH=.deps pytest",
    sandboxImage: "",
    setupCommand: "pip install --target .deps -r requirements.txt",
    needs: ["Installing dependencies must be switched on for the server (SANDBOX_SETUP_ENABLED)."],
  },
  {
    id: "node",
    label: "Node.js (npm)",
    when: "Your repository uses Node.js and its tests run with npm test.",
    testCommand: "npm test",
    sandboxImage: "node:20-slim",
    setupCommand: "npm ci",
    needs: [
      "Installing dependencies must be switched on for the server (SANDBOX_SETUP_ENABLED).",
      "The image node:20-slim must be allowed on the server (ALLOWED_SANDBOX_IMAGES) and downloaded.",
      "The repository needs a package-lock.json, because npm ci refuses to run without one.",
    ],
  },
  {
    id: "no-tests",
    label: "No tests (docs, README or configuration)",
    when: "The repository has no automated tests, or the issue only changes text or settings.",
    testCommand: "echo ok",
    sandboxImage: "",
    setupCommand: "",
    needs: [],
    caution:
      "Nothing is really tested: echo ok always succeeds. You will still see the full change before " +
      "anything is pushed, so read it carefully.",
  },
];

export const CUSTOM_ID = "custom";

/** Which preset the three fields currently match exactly, or ``null`` if they were edited by hand. */
export function matchPreset(values: TestingFields): Preset | null {
  const trimmed = {
    testCommand: values.testCommand.trim(),
    sandboxImage: values.sandboxImage.trim(),
    setupCommand: values.setupCommand.trim(),
  };
  return (
    PRESETS.find(
      (preset) =>
        preset.testCommand === trimmed.testCommand &&
        preset.sandboxImage === trimmed.sandboxImage &&
        preset.setupCommand === trimmed.setupCommand,
    ) ?? null
  );
}

/** The fields a preset fills in. Only these three change; the retries and the rest are left alone. */
export function presetFields(preset: Preset): TestingFields {
  return {
    testCommand: preset.testCommand,
    sandboxImage: preset.sandboxImage,
    setupCommand: preset.setupCommand,
  };
}

export function findPreset(id: string): Preset | null {
  return PRESETS.find((preset) => preset.id === id) ?? null;
}

export interface OtherStack {
  name: string;
  /** A typical official image for the language. */
  image: string;
  /** The usual command that runs its tests. */
  test: string;
  /** What the setup step has to achieve, in words: the exact command depends on the project. */
  setup: string;
  note?: string;
}

/**
 * Starting points for languages the project has not run end to end. They are shown as guidance,
 * not offered as presets. The setup is described rather than given, because each language keeps
 * its downloaded dependencies somewhere a read-only, offline test run cannot reach unless the
 * command points them into the repository folder.
 */
export const OTHER_STACKS: readonly OtherStack[] = [
  {
    name: "Go",
    image: "golang:1.22",
    test: "go test ./...",
    setup: "Download the modules into the repository folder (for example with GOMODCACHE set to a folder inside it).",
  },
  {
    name: "Rust",
    image: "rust:1",
    test: "cargo test --offline",
    setup: "Fetch the crates into the repository folder first (CARGO_HOME pointing inside it).",
  },
  {
    name: "Ruby",
    image: "ruby:3.3-slim",
    test: "bundle exec rspec",
    setup: "Install the gems into a folder inside the repository (bundle config set path).",
  },
  {
    name: "PHP",
    image: "php:8.3-cli",
    test: "vendor/bin/phpunit",
    setup: "Run composer install so the vendor folder lands inside the repository (composer is not in this image).",
  },
  {
    name: ".NET",
    image: "mcr.microsoft.com/dotnet/sdk:8.0",
    test: "dotnet test",
    setup: "Restore the packages into a folder inside the repository first.",
  },
  {
    name: "Java (Maven or Gradle)",
    image: "",
    test: "",
    setup: "",
    note: "Not supported yet: these builds need services the sandbox does not provide.",
  },
];
