# Targets own toolchain, source selection, image format and measurements.
PYTHON ?= python3
ROOT := $(abspath ../..)
TARGET ?= controller
include targets/$(TARGET)/build.mk

NATIVE := $(CURDIR)/build/native
NATIVE_MODES := wide sample tx
.PHONY: native
native: $(addprefix $(NATIVE)/,$(NATIVE_MODES))

.PHONY: FORCE
FORCE:

$(NATIVE)/%: FORCE examples/native/*.h examples/native/main.c examples/native/generate.py core/*.h core/generate.py transport/hex_stream.h
	mkdir -p "$(NATIVE)/$*-include"
	PYTHONPATH="$(CURDIR):$(ROOT)" $(PYTHON) -B examples/native/generate.py $* "$(NATIVE)/$*-include/radioctl_abi.h"
	$(CC) -std=c99 -Wall -Wextra -Werror -pedantic $(CFLAGS) -I"$(NATIVE)/$*-include" \
		-Iexamples/native -Iplatform/native -Icore -Itransport examples/native/main.c -o "$@"

.PHONY: minimal
minimal:
	mkdir -p "$(NATIVE)/minimal-include"
	PYTHONPATH="$(CURDIR):$(ROOT)" $(PYTHON) -B examples/minimal/generate.py "$(NATIVE)/minimal-include/radioctl_abi.h"
	$(CC) -std=c99 -Wall -Wextra -Werror -pedantic $(CFLAGS) -I"$(NATIVE)/minimal-include" \
		-Iexamples/minimal -Iplatform/native -Icore examples/minimal/main.c -o "$(NATIVE)/minimal"
	"$(NATIVE)/minimal"
