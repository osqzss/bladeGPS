# Makefile for Linux etc.

.PHONY: all clean
all: bladegps

SHELL=/bin/bash
CC=gcc
CFLAGS+=-O3 -Wall -I../bladeRF/host/libraries/libbladeRF/include
# Write a .d file per object listing the headers it includes, so that
# changing a header rebuilds the objects that use it.
CPPFLAGS+=-MMD -MP
LDFLAGS=-lm -lpthread -L../bladeRF/host/build/output -lbladeRF

OBJS=bladegps.o gpssim.o

bladegps: $(OBJS)
	${CC} $^ ${LDFLAGS} -o $@

clean:
	rm -f *.o *.d bladegps

-include $(OBJS:.o=.d)
