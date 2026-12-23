#include <opencv2/opencv.hpp>
#include <opencv2/aruco/charuco.hpp>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <string>
#include <vector>

int main(int argc, char** argv) {
    if (argc < 3) {
        std::cerr << "Uso: charuco_calibrate <output_intrinsics.txt> <img1> <img2> ...\n";
        return 1;
    }

    std::string outputPath = argv[1];
    std::vector<std::string> imagePaths;
    for (int i = 2; i < argc; ++i) {
        imagePaths.push_back(argv[i]);
    }

    int squaresX = 5;
    int squaresY = 7;
    float squareLength = 0.04f;
    float markerLength = 0.028f;

    cv::Ptr<cv::aruco::Dictionary> dictionary =
        cv::aruco::getPredefinedDictionary(cv::aruco::DICT_6X6_250);
    cv::Ptr<cv::aruco::CharucoBoard> board =
        cv::aruco::CharucoBoard::create(squaresX, squaresY, squareLength, markerLength, dictionary);
    cv::Ptr<cv::aruco::DetectorParameters> detectorParams =
        cv::aruco::DetectorParameters::create();

    std::vector<std::vector<cv::Point2f>> allCharucoCorners;
    std::vector<std::vector<int>> allCharucoIds;
    cv::Size imageSize(-1, -1);

    for (const auto& path : imagePaths) {
        cv::Mat img = cv::imread(path, cv::IMREAD_COLOR);
        if (img.empty()) {
            std::cerr << "Aviso: nao foi possivel abrir " << path << "\n";
            continue;
        }
        if (imageSize.width < 0) {
            imageSize = img.size();
        }

        std::vector<int> markerIds;
        std::vector<std::vector<cv::Point2f>> markerCorners;
        cv::aruco::detectMarkers(img, dictionary, markerCorners, markerIds, detectorParams);

        if (!markerIds.empty()) {
            cv::Mat charucoCornersMat, charucoIdsMat;
            cv::aruco::interpolateCornersCharuco(
                markerCorners, markerIds, img, board, charucoCornersMat, charucoIdsMat
            );

            if (!charucoCornersMat.empty() && charucoCornersMat.rows >= 6) {
                std::vector<cv::Point2f> cornersVec;
                std::vector<int> idsVec;
                charucoCornersMat.copyTo(cornersVec);
                charucoIdsMat.copyTo(idsVec);
                allCharucoCorners.push_back(cornersVec);
                allCharucoIds.push_back(idsVec);
            } else {
                std::cerr << "Aviso: poucos cantos ChArUco em " << path << "\n";
            }
        }
    }

    if (allCharucoCorners.size() < 3) {
        std::cerr << "Erro: imagens validas insuficientes para calibracao.\n";
        return 2;
    }

    cv::Mat cameraMatrix = cv::Mat::eye(3, 3, CV_64F);
    cv::Mat distCoeffs = cv::Mat::zeros(5, 1, CV_64F);
    std::vector<cv::Mat> rvecs, tvecs;

    double rms = cv::aruco::calibrateCameraCharuco(
        allCharucoCorners,
        allCharucoIds,
        board,
        imageSize,
        cameraMatrix,
        distCoeffs,
        rvecs,
        tvecs
    );

    std::ofstream out(outputPath);
    if (!out.is_open()) {
        std::cerr << "Erro ao escrever " << outputPath << "\n";
        return 3;
    }

    out << std::fixed << std::setprecision(8);
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 3; ++c) {
            out << cameraMatrix.at<double>(r, c);
            if (c < 2) out << " ";
        }
        out << "\n";
    }

    
    std::cout << "Calibracao concluida. RMS = " << rms << "\n";
    std::cout << "Matriz salva em: " << outputPath << "\n";
    return 0;
}
