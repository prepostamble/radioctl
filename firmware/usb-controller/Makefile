PYTHON ?= python3
ARDUINO_CLI ?= arduino-cli
VARIANT ?= uk-869

VARIANTS := uk-869 legacy-868 rx-433
ifeq ($(filter $(VARIANTS),$(VARIANT)),)
$(error VARIANT must be one of $(VARIANTS))
endif

OUT := $(CURDIR)/build/$(VARIANT)
SKETCH := $(OUT)/usb_controller
ROOT := $(abspath ../..)
# The Arduino builder compiles the selected translation units in a flat sketch.
CONTROLLER_SOURCES := core/*.h transport/hex_stream.h transport/ch552/* \
    backends/sx126x/* platform/ch552/* policy/* targets/controller/*
MODE_FLAGS := -DCONTROLLER_RADIOCTL=1 -DCONTROLLER_SCAN=1
ifneq ($(VARIANT),rx-433)
MODE_FLAGS += -DCONTROLLER_TX=1
endif
ifeq ($(VARIANT),uk-869)
MODE_FLAGS += -DCONTROLLER_UK_TX=1
endif

.PHONY: build stage test test-policy simulator

build: stage
	$(ARDUINO_CLI) compile --fqbn CH55xDuino:mcs51:ch552:clock=16internal \
		--build-path "$(OUT)/obj" --output-dir "$(OUT)" \
		--build-property 'compiler.c.extra_flags=--opt-code-size $(MODE_FLAGS)' \
		--build-property 'compiler.cpp.extra_flags=--opt-code-size $(MODE_FLAGS)' "$(SKETCH)"
	$(PYTHON) -B resources.py "$(OUT)/usb_controller.ino.hex" > "$(OUT)/resources.json"

stage:
	mkdir -p "$(SKETCH)"
	cp $(CONTROLLER_SOURCES) "$(SKETCH)/"
	PYTHONPATH="$(ROOT)" $(PYTHON) -B generate_descriptor.py --variant "$(VARIANT)" "$(SKETCH)/radioctl_abi.h"

test: minimal native
	$(MAKE) simulator VARIANT=rx-433
	$(MAKE) test-tx VARIANT=legacy-868
	$(MAKE) test-policy VARIANT=uk-869 FRAMEWORK_BUILD="$(CURDIR)/build"

HOST_FLAGS = -std=c99 -Wall -Wextra -Werror $(CFLAGS) $(MODE_FLAGS) -D__code= -D__xdata= -D__pdata= \
	-Itests/include -I"$(SKETCH)" -include Arduino.h

simulator: stage
	$(CC) $(HOST_FLAGS) '-DRADIOCTL_SIM_SKETCH="$(SKETCH)/usb_controller.ino"' \
		tests/test_radioctl_firmware.c "$(SKETCH)/scanner.c" "$(SKETCH)/tx_policy.c" -o "$(OUT)/controller-sim"

.PHONY: test-tx
test-tx: simulator
	$(CC) $(HOST_FLAGS) tests/test_radio_tx.c "$(SKETCH)/radio_tx.c" "$(SKETCH)/tx_policy.c" -o "$(OUT)/test-tx"
	"$(OUT)/test-tx"

test-policy: test-tx
	$(CC) $(HOST_FLAGS) -DTEST_TX_PINS '-DRADIOCTL_SIM_SKETCH="$(SKETCH)/usb_controller.ino"' \
		tests/test_radioctl_firmware.c "$(SKETCH)/scanner.c" "$(SKETCH)/radio_tx.c" \
		"$(SKETCH)/radio_hal.c" "$(SKETCH)/tx_policy.c" -o "$(OUT)/controller-spi"
	$(CC) $(HOST_FLAGS) -shared -fPIC "$(SKETCH)/tx_policy.c" -o "$(OUT)/tx_policy.so"
	FRAMEWORK_BUILD="$(FRAMEWORK_BUILD)" RADIOCTL_UK_DEVICE="$(OUT)/controller-sim" CONTROLLER_TX_LEDGER="$(OUT)/tx_policy.so" \
		PYTHONPATH="$(ROOT)" $(PYTHON) -B -m unittest discover -s tests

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
