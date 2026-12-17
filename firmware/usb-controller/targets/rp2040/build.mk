RP_BUILD := $(CURDIR)/build/rp2040
.PHONY: build
build:
	PYTHONPATH="$(CURDIR):$(ROOT)" $(PYTHON) -B examples/mixed/generate.py "$(RP_BUILD)/generated"
	cmake -G Ninja -S targets/rp2040 -B "$(RP_BUILD)" -DPICO_BOARD=pico -DPICO_NO_PICOTOOL=1
	cmake --build "$(RP_BUILD)" --parallel 4
	arm-none-eabi-size "$(RP_BUILD)/controller.elf"
