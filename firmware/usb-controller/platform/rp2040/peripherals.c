// SPDX-License-Identifier: GPL-2.0-only
#include "platform.h"
#include "peripherals.h"
#include "hardware/gpio.h"
#include "hardware/sync.h"
#include "hardware/timer.h"

/* One foreground core. The SDK callback owns GPIO edge dispatch on it. */
static volatile uint32_t pending;
static uint32_t routes[NUM_BANK0_GPIOS];

uint32_t platform_ms(void) { return time_us_64() / 1000; }

void rp_output(unsigned pin, bool value)
{
    gpio_init(pin);
    gpio_put(pin, value);
    gpio_set_dir(pin, GPIO_OUT);
}

static void edge(unsigned pin, uint32_t events)
{
    (void)events;
    pending |= routes[pin];
}

void rp_route(const struct rp_device *dev, uint32_t edges)
{
    routes[dev->irq] = 1u << dev->scope;
    gpio_init(dev->irq);
    gpio_pull_down(dev->irq);
    gpio_set_irq_enabled_with_callback(dev->irq, edges, true, edge);
}

bool rp_take(const struct rp_device *dev)
{
    uint32_t saved = save_and_disable_interrupts();
    uint32_t mask = 1u << dev->scope;
    bool raised = (pending & mask) != 0;
    pending &= ~mask;
    restore_interrupts(saved);
    return raised;
}

void rp_setup(struct rp_bus *bus, unsigned clk, unsigned mosi, unsigned miso)
{
    spi_init(bus->spi, bus->baud);
    gpio_set_function(clk, GPIO_FUNC_SPI);
    gpio_set_function(mosi, GPIO_FUNC_SPI);
    gpio_set_function(miso, GPIO_FUNC_SPI);
    bus->failed = false;
}

/* Bounded, full duplex, mode 0. Device-specific readiness and IRQ status
 * belong to the driver. A stuck controller requires explicit bus re-init. */
bool rp_exchange(const struct rp_device *dev, const uint8_t *tx, uint8_t *rx,
                 size_t size, uint32_t timeout_us)
{
    struct rp_bus *bus = dev->bus;
    if (!size || !timeout_us || timeout_us > INT32_MAX || bus->failed ||
        !claim(&bus->lock, dev->scope))
        return false;
    uint32_t start = time_us_32();
    spi_inst_t *spi = bus->spi;
    gpio_put(dev->cs, 0);
    for (size_t i = 0; i < size; ++i) {
        if (time_us_32() - start >= timeout_us)
            goto failed;
        while (!spi_is_writable(spi))
            if (time_us_32() - start >= timeout_us)
                goto failed;
        spi_get_hw(spi)->dr = tx ? tx[i] : 0;
        while (!spi_is_readable(spi))
            if (time_us_32() - start >= timeout_us)
                goto failed;
        uint8_t value = spi_get_hw(spi)->dr;
        if (rx)
            rx[i] = value;
    }
    while (spi_is_busy(spi))
        if (time_us_32() - start >= timeout_us)
            goto failed;
    gpio_put(dev->cs, 1);
    return release(&bus->lock, dev->scope);
failed:
    gpio_put(dev->cs, 1);
    bus->failed = true;
    (void)release(&bus->lock, dev->scope);
    return false;
}
