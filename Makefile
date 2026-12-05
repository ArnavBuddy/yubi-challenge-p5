.PHONY: run test sim docker-build docker-run clean

run: test sim

test:
	PYTHONPATH=. python3 -m unittest discover -s tests -v

sim:
	PYTHONPATH=. python3 -m src.main --accounts 50 --days 504 --seed 42 --output-dir output

docker-build:
	docker build -t yubi-p5-portfolio .

docker-run: docker-build
	docker run --rm -v "$$(pwd)/output:/app/output" yubi-p5-portfolio

clean:
	rm -rf output __pycache__ .pytest_cache src/__pycache__ tests/__pycache__
