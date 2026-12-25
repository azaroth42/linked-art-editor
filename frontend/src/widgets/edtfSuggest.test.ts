import { describe, expect, it } from "vitest";

import { suggestEdtf } from "./edtfSuggest.ts";

describe("suggestEdtf", () => {
  it.each([
    ["c. 1905", "1905~"],
    ["ca 1905", "1905~"],
    ["Circa 1905", "1905~"],
    ["around 1905", "1905~"],
    ["about  1905", "1905~"],
    ["c1905", "1905~"],
    ["1905 (?)", "1905?"],
    ["probably 1905", "1905?"],
    ["1905-1910", "1905/1910"],
    ["1905 – 1910", "1905/1910"],
    ["1905 to 1910", "1905/1910"],
    ["from 1905 to 1910", "1905/1910"],
    ["between 1880 and 1895", "1880/1895"],
    ["before 1905", "../1905"],
    ["after 1905", "1905/.."],
    ["1920s", "192X"],
    ["19th century", "18XX"],
    ["1st century", "00XX"],
    ["1642/07/15", "1642-07-15"],
  ])("reads %s as %s", (text, edtf) => {
    expect(suggestEdtf(text)).toBe(edtf);
  });

  it.each([
    ["an interval that ends before it starts", "1910-1905"],
    ["a day and month whose order is not known", "15/07/1642"],
    ["words it does not know", "sometime in spring"],
    ["nothing", ""],
    ["a month that does not exist", "1642/13/15"],
  ])("offers nothing for %s", (_what, text) => {
    expect(suggestEdtf(text)).toBeNull();
  });
});
