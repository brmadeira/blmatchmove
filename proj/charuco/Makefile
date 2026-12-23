ROOT = ../..
LIBDIR = $(ROOT)/lib
INCLUDE = $(ROOT)/include

OUT1 = charuco_display
OUT2 = charuco_calibrate 
LIBS = 
CPPC = g++ -std=c++17
CFLAGS = -I$(INCLUDE) -L$(LIBDIR) $(LIBS) `pkg-config --cflags --libs opencv4`

install:
	$(CPPC) charuco_display.cxx -o $(OUT1) $(CFLAGS)
	$(CPPC) charuco_calibrate.cxx -o $(OUT2) $(CFLAGS)
	cp $(OUT1) $(OUT2) $(ROOT)/bin

clean:
	rm -f *~ *% core $(OUT)	
