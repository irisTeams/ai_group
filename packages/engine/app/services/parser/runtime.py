"""Initialize native parser dependencies before concurrent upload workers start."""


def warm_file_parsers() -> None:
    # Windows OpenBLAS initialization can deadlock with a blocking stdin reader
    # (numpy/numpy#24290). The desktop entry point calls this before its parent
    # watcher starts. Actual document extraction stays outside the event loop.
    import numpy
    import lxml.etree
    import pypdfium2
    import docx
    import openpyxl
    import pptx
    import xlrd
    import striprtf.striprtf
    import defusedxml.ElementTree
