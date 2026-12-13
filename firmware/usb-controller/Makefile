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
MODE_FLAGS := -DCONTROLLER_RADIOCTL=1 -DCONTROLLER_SCAN=1
ifneq ($(VARIANT),rx-433)
MODE_FLAGS += -DCONTROLLER_TX=1
endif
ifeq ($(VARIANT),uk-869)
MODE_FLAGS += -DCONTROLLER_UK_TX=1
endif

.PHONY: build stage test test-policy

build: stage
	$(ARDUINO_CLI) compile --fqbn CH55xDuino:mcs51:ch552:clock=16internal \
		--build-path "$(OUT)/obj" --output-dir "$(OUT)" \
		--build-property 'compiler.c.extra_flags=--opt-code-size $(MODE_FLAGS)' \
		--build-property 'compiler.cpp.extra_flags=--opt-code-size $(MODE_FLAGS)' "$(SKETCH)"
	$(PYTHON) -B resources.py "$(OUT)/usb_controller.ino.hex" > "$(OUT)/resources.json"

stage:
	mkdir -p "$(SKETCH)"
	cp src/* "$(SKETCH)/"
	PYTHONPATH="$(ROOT)" $(PYTHON) -B generate_descriptor.py --variant "$(VARIANT)" "$(SKETCH)/radioctl_abi.h"

test:
	$(MAKE) test-policy VARIANT=uk-869

HOST_FLAGS = -std=c99 -Wall -Wextra -Werror $(CFLAGS) $(MODE_FLAGS) -D__code= -D__xdata= -D__pdata= \
	-Itests/include -I"$(SKETCH)" -include Arduino.h

test-policy: stage
	$(CC) $(HOST_FLAGS) '-DRADIOCTL_SIM_SKETCH="$(SKETCH)/usb_controller.ino"' \
		tests/test_radioctl_firmware.c "$(SKETCH)/scanner.c" "$(SKETCH)/tx_policy.c" -o "$(OUT)/controller-sim"
	$(CC) $(HOST_FLAGS) tests/test_radio_tx.c "$(SKETCH)/radio_tx.c" "$(SKETCH)/tx_policy.c" -o "$(OUT)/test-tx"
	"$(OUT)/test-tx"
	$(CC) $(HOST_FLAGS) -shared -fPIC "$(SKETCH)/tx_policy.c" -o "$(OUT)/tx_policy.so"
	RADIOCTL_UK_DEVICE="$(OUT)/controller-sim" CONTROLLER_TX_LEDGER="$(OUT)/tx_policy.so" \
		PYTHONPATH="$(ROOT)" $(PYTHON) -B -m unittest discover -s tests
