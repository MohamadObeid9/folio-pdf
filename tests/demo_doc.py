import pymupdf

def make_demo(path, title="Quarterly Report", subtitle="Product & Growth team  |  Q3 2026"):
    d = pymupdf.open()
    for n in range(3):
        p = d.new_page(width=595, height=842)
        p.draw_rect(pymupdf.Rect(0, 0, 595, 150), color=None, fill=(0.36, 0.30, 0.86))
        p.draw_circle((520, 40), 90, color=None, fill=(0.55, 0.45, 0.98), overlay=True)
        p.insert_text((48, 78), title if n == 0 else f"{title} - part {n+1}", fontsize=30, color=(1, 1, 1), fontname="hebo")
        p.insert_text((48, 108), subtitle, fontsize=13, color=(0.88, 0.86, 1))
        body = ("Revenue grew steadily through the quarter, driven by strong adoption of the new reader and editor. "
                "Retention improved across every cohort, and support volume dropped as the onboarding flow was simplified. ")
        p.insert_textbox(pymupdf.Rect(48, 180, 547, 300), body * 2, fontsize=12.5, lineheight=1.45)
        # stat cards
        for i, (num, lab, col) in enumerate([("48.2k", "Active users", (0.36, 0.30, 0.86)),
                                             ("92%", "Retention", (0.10, 0.65, 0.55)),
                                             ("+31%", "Revenue", (0.95, 0.45, 0.20))]):
            x = 48 + i * 170
            p.draw_rect(pymupdf.Rect(x, 320, x + 155, 400), color=None, fill=tuple(0.5 + 0.5 * c for c in col))
            p.insert_text((x + 14, 360), num, fontsize=26, color=col, fontname="hebo")
            p.insert_text((x + 14, 384), lab, fontsize=11, color=(0.25, 0.25, 0.3))
        # bar chart
        p.insert_text((48, 440), "Monthly active users", fontsize=14, color=(0.15, 0.15, 0.2), fontname="hebo")
        heights = [60, 82, 75, 110, 135, 160]
        cols = [(0.36, 0.30, 0.86), (0.45, 0.38, 0.92), (0.1, 0.65, 0.55), (0.2, 0.75, 0.65), (0.95, 0.45, 0.2), (0.98, 0.6, 0.3)]
        for i, (h, c) in enumerate(zip(heights, cols)):
            x = 60 + i * 80
            p.draw_rect(pymupdf.Rect(x, 640 - h, x + 52, 640), color=None, fill=c)
            p.insert_text((x + 8, 658), ["Apr", "May", "Jun", "Jul", "Aug", "Sep"][i], fontsize=10, color=(0.4, 0.4, 0.45))
        p.draw_line((48, 640), (547, 640), color=(0.7, 0.7, 0.75), width=1)
        p.insert_textbox(pymupdf.Rect(48, 690, 547, 790), body, fontsize=12.5, lineheight=1.45)
        p.insert_text((48, 820), f"Page {n+1}", fontsize=10, color=(0.5, 0.5, 0.55))
    d.save(path)

