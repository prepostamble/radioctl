ifeq ($(TARGET),native)
.PHONY: build test
build: minimal native portable
test: build
	FRAMEWORK_BUILD="$(CURDIR)/build" PYTHONPATH="$(ROOT):$(CURDIR)/tests" $(PYTHON) -B -m unittest test_framework.Native test_portable test_schema
endif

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

.PHONY: portable
portable: $(NATIVE)/portable-native $(NATIVE)/portable-capture $(NATIVE)/portable-single

$(NATIVE)/portable-include/radioctl_abi.h: FORCE
	mkdir -p "$(NATIVE)/portable-include"
	PYTHONPATH="$(CURDIR):$(ROOT)" $(PYTHON) -B examples/portable/generate.py "$(NATIVE)/portable-include/radioctl_abi.h"

$(NATIVE)/portable-single: PORT = native
$(NATIVE)/portable-single: COUNT = 1
$(NATIVE)/portable-%: PORT ?= $*
$(NATIVE)/portable-%: COUNT ?= 2
$(NATIVE)/portable-%: $(NATIVE)/portable-include/radioctl_abi.h
	$(CC) -std=c99 -Wall -Wextra -Werror -pedantic $(CFLAGS) -I"$(NATIVE)/portable-include" \
		-DFW_DEFERRED_TX=10000 -DFW_RADIOS=$(COUNT) -Iexamples/portable -Iplatform/$(PORT) -Icore -Itransport -Ipolicy \
		examples/portable/main.c -o "$@"
