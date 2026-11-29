<!-- scholar-pdf-parse v1.2.1 | source: synthetic_2col.pdf | pages: 2 -->
# Table 1 summarizes the four checks we run.

<!-- === page 1 / printed 1 | columns=2 === -->

reproduce.py · generated at run time 1 Introduction Two-column layouts are the common case in scientific PDFs, and naive text extraction reads them line by line across the gutter, so the sentence order no longer matches the page.
<!-- S001 | p.1 | 72.0,69.4,230.7,199.4 -->

This sample exists only to exercise the reading-order logic, not to test any scientific claim of this paper.
<!-- S002 | p.1 | 72.0,223.4,208.9,274.9 -->

2 Method We detect the gutter from a 1pt vertical histogram that counts Check what it proves C1/C4 text kept, order fixed only lines of typical in-column width, C5/C7 tables and outline then order blocks column by column instead of by bare y coordinate.
<!-- S003 | p.1 | 72.0,298.9,222.3,385.4 -->

The full rule set lives in the skill, not in this sample.
<!-- S005 | p.1 | 72.0,444.4,197.8,466.9 -->

3 Results On the synthetic sample the baseline interleaves almost every adjacent pair while the skill output keeps pairs inside a column.
<!-- S006 | p.1 | 306.0,101.4,449.2,170.4 -->

The exact numbers are computed at run time and written to results/metrics.json, so this file never carries a hand-typed score.
<!-- S007 | p.1 | 306.0,194.4,465.6,245.9 -->

4 Conclusion Reading order is the precondition for every downstream step:
<!-- S008 | p.1 | 306.0,269.9,435.4,309.9 -->

translation, question answering and table reuse all break when neighbouring sentences come from different columns.
<!-- S009 | p.1 | 306.0,316.4,462.1,367.9 -->

Fixing it once fixes them all.
<!-- S010 | p.1 | 306.0,391.9,404.3,402.9 -->

## References
<!-- S011 | p.1 | 306.0,426.9,346.9,437.9 -->

[1] Synthetic Sample. 2026. A two-column example generated on the fly by reproduce.py.
<!-- S012 | p.1 | 306.0,444.4,454.5,484.4 -->

[2] Placeholder entry used only to exercise reference parsing. reproduce.py · generated at run time 1 Introduction Two-column layouts are the common case in scientific PDFs, and naive text extraction reads them line by line across the gutter, so the sentence order no longer matches the page. This sample exists only to exercise the reading-order logic, not to test any scientific claim of this paper. 2 Method We detect the gutter from a 1pt vertical histogram that counts Check what it proves C1/C4 text kept, order fixed only lines of typical in-column width, C5/C7 tables and outline then order blocks column by column instead of by bare y coordinate. The full rule set lives in the skill, not in this sample.
<!-- S013 | p.1 | 306.0,508.4,424.7,530.9 -->

<!-- === page 2 / printed 2 | columns=2 === -->

reproduce.py · generated at run time 1 Introduction Two-column layouts are the common case in scientific PDFs, and naive text extraction reads them line by line across the gutter, so the sentence order no longer matches the page.
<!-- S014 | p.2 | 72.0,69.4,230.7,199.4 -->

This sample exists only to exercise the reading-order logic, not to test any scientific claim of this paper.
<!-- S015 | p.2 | 72.0,223.4,208.9,274.9 -->

2 Method We detect the gutter from a 1pt vertical histogram that counts Check what it proves C1/C4 text kept, order fixed only lines of typical in-column width, C5/C7 tables and outline then order blocks column by column instead of by bare y coordinate.
<!-- S016 | p.2 | 72.0,298.9,222.3,385.4 -->

*Table 1 summarizes the four checks we run.*　<!-- S017 | p.2 | 72.0,409.4,228.9,420.4 -->

The full rule set lives in the skill, not in this sample.
<!-- S018 | p.2 | 72.0,444.4,197.8,466.9 -->

3 Results On the synthetic sample the baseline interleaves almost every adjacent pair while the skill output keeps pairs inside a column. The exact numbers are computed at run time and written to results/metrics.json, so this file never carries a hand-typed score.
<!-- S019 | p.2 | 306.0,101.4,449.2,170.4 -->

The exact numbers are computed at run time and written to results/metrics.json, so this file never carries a hand-typed score.
<!-- S020 | p.2 | 306.0,194.4,465.6,245.9 -->

4 Conclusion Reading order is the precondition for every downstream step: translation, question answering and table reuse all break when neighbouring sentences come from different columns. Fixing it once fixes them all.
<!-- S021 | p.2 | 306.0,269.9,435.4,309.9 -->

translation, question answering and table reuse all break when neighbouring sentences come from different columns.
<!-- S022 | p.2 | 306.0,316.4,462.1,367.9 -->

Fixing it once fixes them all.
<!-- S023 | p.2 | 306.0,391.9,404.3,402.9 -->

## References
<!-- S024 | p.2 | 306.0,426.9,346.9,437.9 -->

[1] Synthetic Sample. 2026. A two-column example generated on the fly by reproduce.py.
<!-- S025 | p.2 | 306.0,444.4,454.5,484.4 -->

[2] Placeholder entry used only to exercise reference parsing.
<!-- S026 | p.2 | 306.0,508.4,424.7,530.9 -->

<!-- 参考文献条目共 6 条，明细见 structure.json -->

## 页眉页脚（已剔除，保留供核对）

- p.1：`Synthetic Two-Column Sample for Reading-Order Check`
- p.1：`1`
- p.2：`Synthetic Two-Column Sample for Reading-Order Check`
- p.2：`2`