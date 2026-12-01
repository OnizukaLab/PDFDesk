from AppKit import NSPrintInfo
from Foundation import NSData
from Quartz import PDFDocument, kPDFPrintPageScaleToFit
import pymupdf as pdf

from pdf_document import apply_document_edits, apply_highlights, group_marks, open_document, rasterize


def print_pdf(_owner, data, password, marks, name, _page_count, _current_page):
    page_marks = group_marks(marks)
    with open_document(data, password) as source:
        apply_document_edits(source, marks)
        if any(mark.tool == "墨消し" for mark in marks):
            with pdf.open() as output:
                rasterize(source, output, page_marks)
                print_data = output.tobytes()
        else:
            apply_highlights(source, page_marks)
            print_data = source.tobytes(encryption=pdf.PDF_ENCRYPT_NONE)
    document = PDFDocument.alloc().initWithData_(NSData.dataWithBytes_length_(print_data, len(print_data)))
    print_info = NSPrintInfo.sharedPrintInfo().copy()
    operation = document.printOperationForPrintInfo_scalingMode_autoRotate_(print_info, kPDFPrintPageScaleToFit, True)
    if operation is None:
        raise OSError("印刷設定を開けませんでした。")
    operation.setJobTitle_(name)
    operation.setShowsPrintPanel_(True)
    return bool(operation.runOperation())
