import { describe, expect, it } from "vitest";
import { CUSTOM_ID, OTHER_STACKS, PRESETS, findPreset, matchPreset, presetFields } from "./presets";
import { EMPTY_FORM, buildRequest, validate, type FormValues } from "./validation";

function formWith(fields: Partial<FormValues>): FormValues {
  return { ...EMPTY_FORM, repoUrl: "octocat/hello", issueNumber: "5", ...fields };
}

describe("the presets", () => {
  it("offers the four setups the project has actually run", () => {
    expect(PRESETS.map((preset) => preset.id)).toEqual(["python", "python-packages", "node", "no-tests"]);
  });

  it("starts on the Python preset, which is what the form already holds", () => {
    expect(matchPreset(EMPTY_FORM)?.id).toBe("python");
  });

  it.each(PRESETS.map((preset) => [preset.id, preset] as const))(
    "%s fills in a form the page itself accepts",
    (_id, preset) => {
      const values = formWith(presetFields(preset));
      expect(validate(values)).toEqual({});
    },
  );

  it.each(PRESETS.map((preset) => [preset.id, preset] as const))(
    "%s produces the request the README documents",
    (_id, preset) => {
      const request = buildRequest(formWith(presetFields(preset)));
      expect(request.sandbox_image).toBe(preset.sandboxImage || undefined);
      expect(request.setup_command).toBe(preset.setupCommand || undefined);
    },
  );

  it("the Node preset is exactly the README's example", () => {
    const node = findPreset("node");
    expect(node).toMatchObject({ sandboxImage: "node:20-slim", setupCommand: "npm ci", testCommand: "npm test" });
  });

  it("the Python packages preset is exactly the README's example", () => {
    expect(findPreset("python-packages")).toMatchObject({
      setupCommand: "pip install --target .deps -r requirements.txt",
      testCommand: "env PYTHONPATH=.deps pytest",
      sandboxImage: "",
    });
  });

  it("the no-tests preset says plainly that nothing is tested", () => {
    const preset = findPreset("no-tests");
    expect(preset?.testCommand).toBe("echo ok");
    expect(preset?.caution).toMatch(/nothing is really tested/i);
  });

  it("says what the server must allow whenever a preset needs more than the standard setup", () => {
    for (const preset of PRESETS) {
      const asksForMore = preset.setupCommand !== "" || preset.sandboxImage !== "";
      expect(preset.needs.length > 0, preset.id).toBe(asksForMore);
    }
  });

  it("tells a Node user about the lock file npm ci insists on", () => {
    expect(findPreset("node")?.needs.join(" ")).toMatch(/package-lock\.json/);
  });

  it("only uses images the server's image-name rule accepts", () => {
    for (const preset of PRESETS) {
      expect(validate(formWith(presetFields(preset))).sandboxImage, preset.id).toBeUndefined();
    }
  });

  it("stays within the length the server accepts for commands", () => {
    for (const preset of PRESETS) {
      expect(preset.testCommand.length).toBeLessThanOrEqual(256);
      expect(preset.setupCommand.length).toBeLessThanOrEqual(256);
    }
  });
});

describe("matching the fields back to a preset", () => {
  it("finds the preset the fields were filled from", () => {
    for (const preset of PRESETS) expect(matchPreset(presetFields(preset))?.id).toBe(preset.id);
  });

  it("ignores spaces around what was typed", () => {
    expect(matchPreset({ testCommand: "  npm test ", sandboxImage: " node:20-slim", setupCommand: "npm ci  " })?.id).toBe("node");
  });

  it("finds none once the user changes any one field", () => {
    const node = presetFields(findPreset("node")!);
    expect(matchPreset({ ...node, testCommand: "npm run test:ci" })).toBeNull();
    expect(matchPreset({ ...node, sandboxImage: "node:22-slim" })).toBeNull();
    expect(matchPreset({ ...node, setupCommand: "npm install" })).toBeNull();
  });

  it("treats a mix of two presets as custom", () => {
    expect(matchPreset({ testCommand: "npm test", sandboxImage: "", setupCommand: "" })).toBeNull();
  });
});

describe("looking a preset up", () => {
  it("returns nothing for the custom entry and for unknown ids", () => {
    expect(findPreset(CUSTOM_ID)).toBeNull();
    expect(findPreset("cobol")).toBeNull();
    expect(findPreset("")).toBeNull();
  });

  it("does not look up names that live on every object", () => {
    expect(findPreset("constructor")).toBeNull();
    expect(findPreset("__proto__")).toBeNull();
  });

  it("changes only the three testing fields", () => {
    expect(Object.keys(presetFields(PRESETS[0]!)).sort()).toEqual(["sandboxImage", "setupCommand", "testCommand"]);
  });
});

describe("guidance for other languages", () => {
  it("is guidance, never a one-click preset", () => {
    const ids = new Set<string>(PRESETS.map((preset) => preset.id));
    for (const stack of OTHER_STACKS) expect(ids.has(stack.name.toLowerCase())).toBe(false);
  });

  it("covers the common languages", () => {
    const names = OTHER_STACKS.map((stack) => stack.name);
    for (const wanted of ["Go", "Rust", "Ruby", "PHP", ".NET", "Java (Maven or Gradle)"]) {
      expect(names).toContain(wanted);
    }
  });

  it("gives an image and a test command for every language that can be tried", () => {
    for (const stack of OTHER_STACKS.filter((entry) => !entry.note)) {
      expect(stack.image, stack.name).not.toBe("");
      expect(stack.test, stack.name).not.toBe("");
      expect(stack.setup, stack.name).not.toBe("");
    }
  });

  it("says plainly that Maven and Gradle are not supported", () => {
    const java = OTHER_STACKS.find((entry) => entry.name.startsWith("Java"));
    expect(java?.note).toMatch(/not supported/i);
  });
});
