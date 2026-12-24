# Minimal makefile for Sphinx documentation
#

# You can set these variables from the command line, and also
# from the environment (except SOURCEDIR and BUILDDIR).
PYTHON        ?= python
SPHINXOPTS    ?=
SPHINXBUILD   ?= sphinx-build
PAPER         ?=
SOURCEDIR     = .
BUILDDIR      = _build
LANGUAGE      ?=
JOBS          ?= auto

export PAPER

# Set the default language.
ifndef LANGUAGE
override LANGUAGE = en
endif

# Convert something like "en_US" to "en", because Sphinx does not recognize
# underscores. Country codes should be passed using a dash, e.g. "pt-BR".
LANGUAGEOPT = $(firstword $(subst _, ,$(LANGUAGE)))

ALLSPHINXOPTS = -n -D language=$(LANGUAGEOPT) --jobs $(JOBS) $(SPHINXOPTS) $(O)

# Put it first so that "make" without argument is like "make help".
help:
	@$(SPHINXBUILD) -M help "$(SOURCEDIR)" "$(BUILDDIR)" $(ALLSPHINXOPTS)
	@echo ""
	@echo "Additional Django targets:"
	@echo "  htmlview   to open the index page built by the html target in your browser"
	@echo "  spelling   to check for typos in documentation"
	@echo "  black      to apply the black formatting to code blocks in documentation"
	@echo "  lint       to check for linting errors in documentation"
	@echo "  epubcheck  to validate the epub build with EPUBCheck"
	@echo "  check      to run spelling, black, and lint checks"

htmlview: html
	$(PYTHON) -m webbrowser "$(BUILDDIR)/html/index.html"

black:
	$(PYTHON) blacken-sources.py
	@echo
	@echo "Code blocks in documentation are properly formatted ✅"

lint:
	$(PYTHON) lint.py
	@echo
	@echo "Documentation lint complete."

epubcheck: epub
	$(PYTHON) -m epubcheck "$(BUILDDIR)/epub/Django.epub"

check:
	@echo "=== Spelling check ==="; \
	$(MAKE) --no-print-directory SPHINXOPTS="-q -W" spelling; SPELLING=$$?; \
	echo ""; \
	echo "=== Code formatting check ==="; \
	$(MAKE) --no-print-directory black; BLACK=$$?; \
	echo ""; \
	echo "=== Lint check ==="; \
	$(MAKE) --no-print-directory lint; LINT=$$?; \
	echo ""; \
	if [ $$SPELLING -ne 0 ] || [ $$BLACK -ne 0 ] || [ $$LINT -ne 0 ]; then \
		echo "Some checks failed."; \
		exit 1; \
	fi; \
	echo "All style and spelling checks passed."

.PHONY: help htmlview black lint epubcheck check Makefile

# Catch-all target: route all unknown targets to Sphinx using the new
# "make mode" option.  $(O) is meant as a shortcut for $(SPHINXOPTS).
%: Makefile
	@$(SPHINXBUILD) -M $@ "$(SOURCEDIR)" "$(BUILDDIR)" $(ALLSPHINXOPTS)
