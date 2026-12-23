DIRS = base bin include lib proj

install:
	cd base; make install; cd ..;
	cd proj; make install; cd ..;
	mkdir -p blmatchmove/matchmove;
	cp -r bin blmatchmove/matchmove;
	cp __init__.py blmatchmove;
	zip -r blmatchmove.zip blmatchmove;
	 
clean:
	cd proj; make clean; cd ..;
	cd base; make clean; cd ..;
	cd bin; rm -f *; cd ..;
	cd lib; rm -f *; cd ..;
	cd include; rm -f *; cd ..;
	rm -r blmatchmove.zip blmatchmove;








