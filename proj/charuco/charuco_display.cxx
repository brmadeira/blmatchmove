#include <opencv2/opencv.hpp>
#include <opencv2/aruco/charuco.hpp>
#include <iostream>

int main(int argc, char** argv) {
    int squaresX = 5;
    int squaresY = 7;
    float squareLength = 0.04f;
    float markerLength = 0.028f;
    int width = 1280;
    int height = 720;

    if (argc >= 3) {
        width = std::stoi(argv[1]);
        height = std::stoi(argv[2]);
    }

    cv::Ptr<cv::aruco::Dictionary> dictionary =
        cv::aruco::getPredefinedDictionary(cv::aruco::DICT_6X6_250);
    cv::Ptr<cv::aruco::CharucoBoard> board =
        cv::aruco::CharucoBoard::create(squaresX, squaresY, squareLength, markerLength, dictionary);

    cv::Mat boardImage;
    board->draw(cv::Size(width, height), boardImage, 20, 1);

    cv::imwrite("charuco_board.png", boardImage);

    const std::string winName = "ChArUco Pattern (ESC or Q to close)";
    cv::namedWindow(winName, cv::WINDOW_NORMAL);
    cv::resizeWindow(winName, width, height);

    while (true) {
        cv::imshow(winName, boardImage);
        int key = cv::waitKey(30);
        if (key == 27 || key == 'q' || key == 'Q') {
            break;
        }
    }

    cv::destroyAllWindows();
    return 0;
}
