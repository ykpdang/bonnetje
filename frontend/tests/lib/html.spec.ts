import { describe, expect, it } from "vitest";
import { escapeHtml, htmlLines } from "../../src/lib/html";

describe("escapeHtml", () => {
  it("replaces the characters HTML treats specially", () => {
    expect(escapeHtml(`<a href="x" title='y'>&</a>`)).toBe("&lt;a href=&quot;x&quot; title=&#39;y&#39;&gt;&amp;&lt;/a&gt;");
  });

  it("leaves plain text alone", () => {
    expect(escapeHtml("500 g · € 1,99")).toBe("500 g · € 1,99");
  });
});

describe("htmlLines", () => {
  it("escapes each line and joins them with line breaks", () => {
    expect(htmlLines(["<b>a</b>", "b"])).toBe("&lt;b&gt;a&lt;/b&gt;<br>b");
  });
});
