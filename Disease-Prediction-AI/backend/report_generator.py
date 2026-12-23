from fpdf import FPDF


def generate_pdf(records, total):
    pdf = FPDF()
    if total > len(records):
        pdf.add_page()
        pdf.set_font("Helvetica", size=12)
        pdf.multi_cell(0, 9, f"This PDF shows the newest {len(records)} of {total} records. "
                             "Download the CSV for all of them.")
    for record in records:
        pdf.add_page()
        pdf.set_font("Helvetica", size=14)
        pdf.cell(0, 10, "Diabetes Risk Report", align="C", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(6)
        pdf.set_font("Helvetica", size=12)
        for key, value in record.items():
            if key == "prediction":
                high = value in ("High Risk", "Very high Risk")
                pdf.set_text_color(*((200, 0, 0) if high else (0, 0, 0)))
            line = f"{key.replace('_', ' ').title()}: {value}"
            # Built-in PDF fonts only cover latin-1.
            pdf.multi_cell(0, 9, line.encode("latin-1", "replace").decode("latin-1"),
                           new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(0, 0, 0)
    return bytes(pdf.output())
