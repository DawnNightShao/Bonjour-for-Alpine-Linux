CC = gcc
CFLAGS = -O2 -Wall -I. -Ilvgl -I/usr/include/freetype2 -DLV_CONF_INCLUDE_SIMPLE
LDFLAGS = -lfreetype -lm -lpthread

LVGL_SRCS := $(shell find lvgl/src -name '*.c')
LVGL_OBJS := $(LVGL_SRCS:.c=.o)

TARGET = bonjour_lvgl

all: $(TARGET)

$(TARGET): main.o $(LVGL_OBJS)
	$(CC) -o $@ $^ $(LDFLAGS)

%.o: %.c
	$(CC) $(CFLAGS) -c $< -o $@

clean:
	rm -f $(TARGET) main.o $(LVGL_OBJS)
